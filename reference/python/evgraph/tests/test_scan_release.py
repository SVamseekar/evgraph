import importlib
import subprocess

import pytest

from evgraph import scan_release
from evgraph.adapters._github_client import GitHubError, repo_from_git_remote
from evgraph.packs import PackError, read_pack
from evgraph_core import AdapterError
from github_fakes import FakeClient, add_pull, check_run, commit, range_routes, review
from pack_files import catalog, raw, rule, task


# `evgraph.scan` is also the name of a function, so the module is looked up by its path.
scan_module = importlib.import_module("evgraph.scan")


def git_repo(path, url=None):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if url is not None:
        subprocess.run(["git", "-C", str(path), "remote", "add", "origin", url], check=True)
    return path


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/o/r.git",
        "https://github.com/o/r",
        "https://github.com/o/r/",
        "https://user:secret@github.com/o/r.git",
        "git@github.com:o/r.git",
        "ssh://git@github.com/o/r.git",
        "ssh://git@ssh.github.com:443/o/r.git",
    ],
)
def test_repo_from_remote(tmp_path, url):
    assert repo_from_git_remote(git_repo(tmp_path, url)) == "o/r"


@pytest.mark.parametrize(
    "url", [None, "https://user:secret@gitlab.com/o/r.git", "https://github.com.example.com/o/r", "git@work:o/r.git"]
)
def test_other_host_or_no_remote_says_use_repo(tmp_path, url):
    with pytest.raises(GitHubError) as error:
        repo_from_git_remote(git_repo(tmp_path, url))
    assert "--repo" in str(error.value)
    assert "secret" not in str(error.value)


def test_folder_outside_git_says_use_repo(tmp_path):
    with pytest.raises(GitHubError, match="--repo"):
        repo_from_git_remote(tmp_path)


@pytest.fixture
def fake_github(monkeypatch):
    routes = range_routes([commit("a"), commit("d")])
    add_pull(routes, 7, ["a"], reviews=[review(1)], runs=[check_run(11)])
    client = FakeClient(routes)
    monkeypatch.setattr(scan_module, "GitHubClient", lambda token: client)
    return client


@pytest.mark.parametrize("repo", ["o/r/../x", "o", "o/..", "./r", "o/r?x=1", "o/r\n", "", "o r/x"])
def test_bad_repo_name_rejected(fake_github, repo):
    with pytest.raises(ValueError, match="OWNER/NAME"):
        scan_release(repo=repo, token="t")
    assert fake_github.requests == []


def test_scan_release_runs_all_rules(fake_github):
    report = scan_release("v1.1.0", repo="o/r", token="t")
    assert {f.rule_id for f in report.findings} == {
        "release-history-continuous",
        "change-has-pull-request",
        "change-reviewed-by-second-person",
        "approval-covers-merged-code",
        "checks-passed-before-merge",
        "release-checks-passed",
    }


def test_repo_defaults_to_the_git_remote(fake_github, monkeypatch):
    monkeypatch.setattr(scan_module, "repo_from_git_remote", lambda: "o/r")
    assert scan_release(token="t").findings
    assert fake_github.requests[0] == "/repos/o/r"


def test_missing_token_is_an_adapter_error(monkeypatch):
    def none(explicit):
        raise GitHubError("no GitHub token found")

    monkeypatch.setattr(scan_module, "find_token", none)
    with pytest.raises(AdapterError, match="no GitHub token"):
        scan_release(repo="o/r")


def install(monkeypatch, *contents):
    files = [(f"demo/{number}.json", raw(content)) for number, content in enumerate(contents)]
    monkeypatch.setattr("evgraph.packs.discovery.installed_files", lambda: files)


def lookups(report):
    return {node.attributes["place"] for node in report.graph.nodes if node.type == "Lookup"}


DEMO = catalog(task("D.1", rule("change-reviewed-by-second-person")))
BROKEN = catalog(task("D.1", rule("no-such-rule")))


def test_broken_pack_stops_before_github_is_asked(fake_github, monkeypatch):
    install(monkeypatch, BROKEN)
    for framework in (None, "demo", read_pack(raw(BROKEN), "demo/demo.json")):
        with pytest.raises(PackError, match="no-such-rule"):
            scan_release(repo="o/r", token="t", framework=framework)
    assert fake_github.requests == []


@pytest.mark.parametrize("none", ["none", "None"])
def test_framework_none_gives_the_plain_report(fake_github, monkeypatch, none):
    install(monkeypatch, DEMO)
    report = scan_release(repo="o/r", token="t", framework=none)
    assert report.framework is None
    assert "code-analysis" not in lookups(report)
    assert "It is not a compliance verdict." in report.to_text()
    assert report.to_dict()


def test_framework_none_asks_nothing_about_files(fake_github, monkeypatch):
    install(monkeypatch, DEMO)
    with_routes = scan_release(repo="o/r", token="t", framework="none").to_text()
    asked = sorted(fake_github.requests)
    places = ("/git/trees/", "/assets", "/rule", "/branches/", "/environments", "/private-", "ref:", "advisories", "/alerts")
    added = [route for route in fake_github.routes if route == "/repos/o/.github" or any(p in route for p in places)]
    assert len(added) == 13
    for route in added:
        del fake_github.routes[route]
    fake_github.requests.clear()
    assert scan_release(repo="o/r", token="t", framework="none").to_text() == with_routes
    assert sorted(fake_github.requests) == asked


@pytest.mark.parametrize("framework", [None, "demo", "demo@1.0", read_pack(raw(DEMO), "demo/demo.json")])
def test_chosen_framework_gives_the_framework_report(fake_github, monkeypatch, framework):
    install(monkeypatch, DEMO)
    report = scan_release(repo="o/r", token="t", framework=framework)
    assert report.framework.pack.framework == "demo"
    assert "code-analysis" in lookups(report)
    assert "Demo Rules 1.0. The mapping was not reviewed by an expert." in report.to_text()


def test_without_an_installed_pack_the_report_is_plain(fake_github):
    report = scan_release(repo="o/r", token="t")
    assert report.framework is None
    assert "code-analysis" not in lookups(report)
