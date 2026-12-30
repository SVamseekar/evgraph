import importlib
import pkgutil
import subprocess

import pytest

from evgraph import reporters, scan_release
from evgraph.adapters import _package_sites
from evgraph.adapters._github_client import GitHubClient, GitHubError, repo_from_git_remote
from evgraph.packs import PackError, read_pack
from evgraph.reporters import (
    framework_text_reporter,
    json_reporter,
    markdown_reporter,
    oscal_reporter,
    sarif_reporter,
    text_reporter,
)
from evgraph_core import AdapterError
from github_fakes import FakeClient, add_files, add_pull, blob_id, check_run, commit, range_routes, review
from pack_files import catalog, raw, rule, task
from site_fakes import SiteOpener, github, pypi_routes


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
    assert "security-tools" not in lookups(report)
    assert "It is not a compliance verdict." in report.to_text()
    assert report.to_dict()


def test_framework_none_asks_nothing_about_files(fake_github, monkeypatch):
    install(monkeypatch, DEMO)
    with_routes = scan_release(repo="o/r", token="t", framework="none").to_text()
    asked = sorted(fake_github.requests)
    places = ("/git/trees/", "/assets", "/rule", "/branches/", "/environments", "/private-", "ref:",
              "advisories", "/alerts")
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
    assert "security-tools" in lookups(report)
    assert "Demo Rules 1.0. The mapping was not reviewed by an expert." in report.to_text()


def test_without_an_installed_pack_the_report_is_plain(fake_github):
    report = scan_release(repo="o/r", token="t")
    assert report.framework is None
    assert "security-tools" not in lookups(report)


# --- No output shows an open alert ---

ALERTS = "/repos/o/r/dependabot/alerts"
# The number is long, so that it is not in a report by chance, as a part of a uuid.
OPEN_WORDS = ("471147114711", "leaky-package", "GHSA-open-open-open", "open hole")
SENTENCE = "Evgraph does not show open alerts, whether or not there are any"
RENDERERS = {
    "framework_text_reporter": lambda report: framework_text_reporter.to_framework_text(report.graph, report.framework),
    "json_reporter": lambda report: json_reporter.to_json(report.graph, list(report.findings)),
    "markdown_reporter": lambda report: markdown_reporter.to_markdown(report.graph, list(report.findings)),
    "oscal_reporter": lambda report: oscal_reporter.to_oscal_assessment_results(report.graph, list(report.findings)),
    "sarif_reporter": lambda report: sarif_reporter.to_sarif(report.graph, list(report.findings)),
    "text_reporter": lambda report: text_reporter.to_text(report.graph, report.findings),
}


def alert(state):
    """An alert with a word of OPEN_WORDS in every field that could name it."""
    return {
        "number": int(OPEN_WORDS[0]),
        "state": state,
        "html_url": f"https://github.com/o/r/security/dependabot/{OPEN_WORDS[0]}",
        "security_advisory": {"ghsa_id": OPEN_WORDS[2], "summary": OPEN_WORDS[3]},
        "dependency": {"package": {"name": OPEN_WORDS[1]}},
        "fixed_at": "2026-01-02T00:00:00Z" if state == "fixed" else None,
        "dismissed_at": None,
    }


def alert_report(fake_github, *alerts):
    fake_github.routes[ALERTS] = list(alerts)
    pack = read_pack(raw(catalog(task("D.1", rule("dependabot-alerts-handled")))), "demo/demo.json")
    return scan_release(repo="o/r", token="t", framework=pack)


@pytest.mark.parametrize("handled", [0, 3])
def test_the_report_always_says_that_open_alerts_are_not_shown(fake_github, handled):
    text = " ".join(alert_report(fake_github, *[alert("fixed")] * handled).to_text().split())
    assert text.count(SENTENCE) == 1


def test_every_reporter_is_checked():
    assert set(RENDERERS) == {module.name for module in pkgutil.iter_modules(reporters.__path__)}


@pytest.mark.parametrize("name", RENDERERS)
def test_no_output_holds_an_alert(fake_github, name):
    text = RENDERERS[name](alert_report(fake_github, *[alert("fixed")] * 3))
    assert "3 fixed" in text
    assert not any(word in text for word in OPEN_WORDS)


@pytest.mark.parametrize("fixed, sentence", [
    ("1.1", "v1.1.0 has that number for GHSA-0000-0000-0001"),
    # v1.1.0 has the hole that 1.1.4 closed.
    (">=1.0.5 <1.1.0 || >=1.1.4", "Evgraph found no release on GitHub with the number of a fixed version"),
])
def test_only_a_release_with_the_number_of_a_fix_is_named(fake_github, fixed, sentence):
    fake_github.routes["/repos/o/r/security-advisories"] = [{
        "ghsa_id": "GHSA-0000-0000-0001",
        "state": "published",
        "severity": "high",
        "published_at": "2026-01-10T00:00:00Z",
        "vulnerabilities": [{"package": None, "patched_versions": fixed}],
    }]
    pack = read_pack(raw(catalog(task("D.1", rule("fixed-version-released")))), "demo/demo.json")
    text = " ".join(scan_release(repo="o/r", token="t", framework=pack).to_text().split())
    assert sentence in text
    assert ("has that number for" in text) == (fixed == "1.1")


def test_an_open_alert_gives_no_report(fake_github):
    with pytest.raises(AdapterError) as error:
        alert_report(fake_github, alert("fixed"), alert("open"))
    assert not any(word in str(error.value) for word in OPEN_WORDS)


# --- PyPI and npm ---

TOKEN = "ghp_secret123"
SITE_PACK = read_pack(raw(catalog(task("D.1", rule("package-site-names-repository")))), "demo/demo.json")


def test_the_option_needs_a_framework(fake_github):
    for framework in (None, "none"):
        with pytest.raises(ValueError) as error:
            scan_release(repo="o/r", token="t", framework=framework, package_sites=True)
        assert str(error.value) == "--package-sites needs a framework"
    assert fake_github.requests == []


@pytest.fixture
def sites(fake_github, monkeypatch):
    """Stands for PyPI, which has the package of the release."""
    add_files(fake_github.routes, {"pyproject.toml": '[project]\nname = "x"\nversion = "1.1.0"\n'})
    opener = SiteOpener(pypi_routes("x", {"x-1.1.0.tar.gz": github("o/r")}, "1.1.0"))
    monkeypatch.setattr(_package_sites, "build_opener", lambda: opener)
    return opener


def site_text(**options):
    return " ".join(scan_release(repo="o/r", token=TOKEN, framework=SITE_PACK, **options).to_text().split())


def test_the_option_asks_the_site(sites):
    assert "PyPI lists provenance for x 1.1.0 that names this repository, for 1 of 1 file" in site_text(package_sites=True)
    assert len(sites.requests) == 2


def test_no_site_is_asked_without_the_option(sites, fake_github):
    assert "PyPI and npm were not checked. The option --package-sites switches this on" in site_text()
    assert sites.requests == []
    assert f"object:{blob_id('pyproject.toml')}" not in fake_github.requests


def test_no_token_reaches_a_package_site(sites, fake_github, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)
    site_text(package_sites=True)
    assert sites.requests
    for request in sites.requests:
        assert {name for name, _ in request.header_items()} == {"User-agent", "Accept"}
        assert request.data is None
        assert TOKEN not in request.full_url + repr(request.header_items())
        assert not any(word in request.full_url for word in ("o/r", "github"))


def test_the_two_clients_share_no_opener(real_site_opener):
    first, second = GitHubClient(TOKEN)._opener, real_site_opener()
    assert first is not second and TOKEN not in repr(vars(second))
