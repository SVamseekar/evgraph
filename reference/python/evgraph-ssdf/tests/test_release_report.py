"""The finished report about known security tools: recorded answers of GitHub in, printed text out."""

import hashlib
import importlib
import importlib.util
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from evgraph import scan_release
from evgraph.adapters import _package_sites

# `evgraph.scan` is also the name of a function, so the module is looked up by its path.
scan_module = importlib.import_module("evgraph.scan")


def _of_evgraph(name):
    """A module of stand-ins from the tests of the package evgraph."""
    path = Path(__file__).resolve().parents[2] / "evgraph" / "tests" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fakes = _of_evgraph("github_fakes")
site_fakes = _of_evgraph("site_fakes")

TODAY = "(as of today, not at the release)"
FILE = ".github/workflows/scan.yml"
CODEQL = """on: push
jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: github/codeql-action/analyze@v4
"""
STEPS = ("Run actions/checkout@v7", "Run github/codeql-action/analyze@v4")
RAN = "CodeQL ran and finished on the released commit."
NO_SBOM_PROOF = (
    "Does not show that an SBOM is complete or correct, or that provenance on a package site is genuine."
)
NO_ROLE_PROOF = (
    "Does not show that GitHub asked for the approvals of code owners, or that people know or perform their other roles."
)
NO_ORIGIN_PROOF = (
    "Does not show that a signature or the provenance on a package site is genuine, or who built files whose checksums "
    "match; a release attestation is not build provenance."
)
REQUIRED = "Today, a rule on the branch main requires the check scan; on the released commit, a job of that name"


def codeql_ran(routes):
    fakes.add_workflow(routes, FILE, CODEQL)
    fakes.add_run(routes, 1, FILE, fakes.job(11, "scan", *STEPS))
    fakes.add_checks(routes, "new", [fakes.check_run(11, "scan")])


def require(routes, *names):
    checks = {"required_status_checks": [{"context": name} for name in names]}
    fakes.add_branch(routes, "main", rules=[{"type": "required_status_checks", "parameters": checks}])


@pytest.fixture
def report(monkeypatch):
    """Gives the report of a release with one change, published ten days ago, after changes to GitHub's answers."""

    def build(*changes, package_sites=False) -> str:
        routes = fakes.range_routes([fakes.commit("a")])
        published = datetime.now(timezone.utc) - timedelta(days=10)
        routes["/repos/o/r/releases/latest"]["published_at"] = published.strftime("%Y-%m-%dT%H:%M:%SZ")
        for change in changes:
            change(routes)
        monkeypatch.setattr(scan_module, "GitHubClient", lambda token: fakes.FakeClient(routes))
        return scan_release(repo="o/r", token="t", framework="ssdf", package_sites=package_sites).to_text()

    return build


def tasks(text) -> dict[str, str]:
    """What is printed for each task, without line breaks."""
    entries = re.split(r"^  (?=[A-Z]{2}\.\d)", text.split("Cannot be seen in a repository")[0], flags=re.MULTILINE)
    found = {}
    for entry in entries[1:]:
        body = re.split(r"\n\n|\n  Not visible from here:", entry)[0]
        numbers, said = re.fullmatch(r"([A-Z]{2}[.\d]+(?:, [A-Z]{2}[.\d]+)*)  (.*)", body.strip(), re.DOTALL).groups()
        found |= dict.fromkeys(numbers.split(", "), " ".join(said.split()))
    return found


def test_a_tool_that_ran_is_under_its_tasks(report):
    said = tasks(report(codeql_ran))
    assert said["PW.7.2"].endswith(
        f"{RAN} Recorded by GitHub. Does not show that a reviewer looked for security problems."
    )
    assert said["PO.3.3"] == f"{RAN} Recorded by GitHub. Does not show that records are complete, reviewed or kept."
    assert "Related: The workflow file scan.yml names CodeQL. Reason: not there." in said["PO.3.1"]
    # A code analysis tool is no dependency scanner and no security test.
    assert "did not recognize a dependency scanner" in said["PW.4.4"]
    assert "did not recognize a fuzzing or dynamic testing tool" in said["PW.8.2"]


def test_a_required_check_that_runs_a_tool(report):
    said = tasks(report(codeql_ran, lambda routes: require(routes, "scan")))
    for task_id in ("PO.3.1", "PO.4.1", "PW.7.1"):
        assert f"{REQUIRED} ran CodeQL." in said[task_id], task_id
        assert f"ran CodeQL {TODAY}" not in said[task_id]
        assert "Recorded by GitHub." in said[task_id]
    assert said["PO.4.2"] == (
        f"{REQUIRED} is set up to run CodeQL. {RAN} Recorded by GitHub. "
        "Does not show that the results are protected, or that the check was required at the release."
    )
    assert f"{REQUIRED} ran CodeQL, but no known fuzzing or dynamic testing tool." in said["PW.8.1"]
    assert "Recorded by GitHub" not in said["PW.8.1"]


def test_a_dependency_scanner_and_a_fuzzer_that_ran(report):
    fuzzers = "google/clusterfuzzlite/actions/run_fuzzers@v1"

    def change(routes):
        tools = f"      - run: govulncheck ./...\n      - uses: {fuzzers}\n"
        fakes.add_workflow(routes, FILE, CODEQL.replace("      - uses: github/codeql-action/analyze@v4\n", tools))
        steps = ("Run actions/checkout@v7", "Run govulncheck ./...", f"Run {fuzzers}")
        fakes.add_run(routes, 1, FILE, fakes.job(11, "scan", *steps))
        fakes.add_checks(routes, "new", [fakes.check_run(11, "scan")])
        require(routes, "scan")

    said = tasks(report(change))
    assert said["PW.4.4"].startswith("govulncheck ran and finished on the released commit. ")
    assert said["PW.4.4"].endswith("Recorded by GitHub. Does not show that components have no vulnerabilities.")
    assert said["PW.8.2"] == (
        "ClusterFuzzLite ran and finished on the released commit. "
        "Recorded by GitHub. Does not show that ordinary tests concern security."
    )
    assert said["PW.8.1"].startswith(f"{REQUIRED} ran ClusterFuzzLite. ")
    assert said["PW.8.1"].endswith("Recorded by GitHub. Does not show that the tests are suitable.")
    assert "did not recognize a code analysis tool" in said["PW.7.2"]


def test_a_scheduled_scan_has_its_date_and_is_of_today(report):
    text = CODEQL.replace("on: push", "on:\n  schedule:\n    - cron: '0 0 * * 0'")

    def change(routes):
        fakes.add_workflow(routes, FILE, text)
        fakes.add_scheduled_run(routes, 2, FILE, text, fakes.job(21, "scan", *STEPS), at="2026-01-20T00:00:00Z")

    said = tasks(report(change))
    assert said["RV.1.2"] == (
        f"A scheduled run of CodeQL that started on 2026-01-20 finished, on the branch main {TODAY}. "
        "Recorded by GitHub. Does not show that the scan looked at the code of this release."
    )
    for task_id in ("PO.3.3", "PW.7.2"):  # the run was for a later commit
        assert "GitHub lists no run of it for this commit." in said[task_id]
        assert TODAY not in said[task_id]


def test_a_test_folder_is_only_related(report):
    said = tasks(report(lambda routes: fakes.add_files(routes, {"tests/test_a.py": "x"})))["PW.8.1"]
    assert said.endswith("Related: The top folder has a folder named tests. Reason: not there.")
    assert "Recorded by GitHub" not in said and "Found only" not in said


def test_a_release_without_any_tool(report):
    text = report(lambda routes: fakes.add_checks(routes, "new", [fakes.check_run(11, "build")]))
    said = tasks(text)
    assert said["PO.3.3"] == (
        "Evgraph did not recognize a security tool in the workflow runs of the released commit. "
        "1 other check ran: build. Reason: not there."
    )
    assert said["RV.1.2"] == (
        "Evgraph did not recognize a known security tool in a workflow file at the release that has a schedule. "
        "Reason: not there."
    )
    assert "Recorded by GitHub" not in text.split("Was it scanned")[1].split("Can users check")[0]


def test_no_visible_task_is_left_unchecked(report):
    text = report()
    assert "does not check this yet" not in text
    assert "this check gave no answer" not in text
    assert len(tasks(text)) == 30


POLICY = "Report a vulnerability to security@example.org or use private vulnerability reporting on GitHub."
NAMED = "SECURITY.md names private reporting on GitHub"


def policy_and_setting(enabled):
    def change(routes):
        fakes.add_files(routes, {"SECURITY.md": POLICY})
        routes["/repos/o/r/private-vulnerability-reporting"] = {"enabled": enabled}

    return change


def test_a_policy_that_agrees_with_the_setting_is_cross_checked(report):
    said = tasks(report(policy_and_setting(True)))["RV.1.3"]
    assert f"{NAMED}, and it is switched on {TODAY}." in said
    assert said.endswith("Found and cross-checked. Does not show that anyone answers.")


def test_a_policy_that_disagrees_with_the_setting_is_only_found(report):
    said = tasks(report(policy_and_setting(False)))["RV.1.3"]
    assert "SECURITY.md" in said.split(NAMED)[0]  # that the policy was found
    assert f"{NAMED}, but it is switched off {TODAY}." in said
    assert said.endswith("Found only. Does not show that anyone answers.")
    assert "cross-checked" not in said


def test_a_policy_that_asks_for_email_is_not_said_to_name_private_reporting(report):
    def change(routes):
        policy_and_setting(True)(routes)
        fakes.add_files(routes, {"SECURITY.md": "Please submit a security advisory to security@example.org."})

    said = tasks(report(change))["RV.1.3"]
    assert "evgraph did not recognize private reporting on this repository in the security policy." in said
    assert "cross-checked" not in said


def test_the_mark_of_today_stands_only_behind_an_answer_that_rests_on_the_setting(report):
    def change(routes):
        fakes.add_files(routes, {"SECURITY.md": "We do not use private vulnerability reporting."})

    answer = "but evgraph could not tell whether it asks for it on GitHub"
    assert f"SECURITY.md mentions private reporting, {answer}. " in tasks(report(change))["RV.1.3"]
    # The setting has an answer of its own, which is marked.
    assert f"{answer} {TODAY}" not in tasks(report(change))["RV.1.3"]


def test_no_address_of_the_policy_is_printed(report):
    for enabled in (True, False):
        assert "@" not in report(policy_and_setting(enabled))


def test_an_advisory_that_agrees_with_the_database_is_only_found(report):
    advisory = {
        "ghsa_id": "GHSA-0000-0000-0001",
        "severity": "high",
        "vulnerabilities": [{"package": {"ecosystem": "pip", "name": "widget"}, "patched_versions": "1.1.0"}],
    }
    reviewed = {
        "ghsa_id": advisory["ghsa_id"],
        "severity": "high",
        "withdrawn_at": None,
        "vulnerabilities": [{"first_patched_version": "1.1.0"}],
    }

    def change(routes):
        routes["/repos/o/r/security-advisories"] = [
            {**advisory, "state": "published", "published_at": "2026-01-10T00:00:00Z"}
        ]
        routes["/advisories"] = [reviewed]

    said = tasks(report(change))["RV.2.1"]
    assert "agree" in said
    assert "Found only. Does not show that all vulnerabilities were studied." in said
    assert "cross-checked" not in said


def test_each_other_comparison_is_under_its_task(report):
    record = "docs/adr/1.md"

    def change(routes):
        codeql_ran(routes)
        files = {
            FILE: CODEQL,
            "docs/secure-coding.md": "# Secure coding standard\nWe run CodeQL.\n",
            record: "# Security of tokens\nWhy.\nhttps://github.com/o/r/pull/7\n",
        }
        fakes.add_files(routes, files)
        routes["pullRequest:7"] = {
            "mergedAt": "2026-01-05T00:00:00Z",
            "files": {"totalCount": 1, "nodes": [{"path": "src/a.py"}]},
        }
        fakes.add_release_texts(routes, {"x.zip": b"x"})
        digest = hashlib.sha256(b"x").hexdigest()
        fakes.add_release_texts(routes, {"checksums.txt": f"{digest}  x.zip\n"})

    said = tasks(report(change))
    for task_id, statement in {
        "PS.2.1": "The checksum file states the SHA-256 that GitHub recorded for 1 of 2 release files",
        "PW.5.1": f"docs/secure-coding.md names CodeQL. {RAN}",
        "PW.1.2": f"{record} links to pull request #7, merged before the release",
    }.items():
        assert statement in said[task_id], task_id
    assert "Found and cross-checked." in said["PW.5.1"]
    assert "Found and cross-checked." in said["PW.1.2"]
    assert said["PS.2.1"].endswith(f"Found and cross-checked. {NO_ORIGIN_PROOF}")


def sbom_with(*components):
    """An SBOM on the release, and a lockfile that has a 1.0.0."""

    def change(routes):
        fakes.add_files(routes, {"go.mod": "module github.com/o/r\n\nrequire example.org/a v1.0.0\n"})
        parts = [{"purl": f"pkg:golang/{component}"} for component in components]
        fakes.add_release_texts(routes, {"r.cdx.json": json.dumps({"bomFormat": "CycloneDX", "components": parts})})

    return change


def test_an_sbom_that_agrees_with_the_lockfile_is_cross_checked(report):
    said = tasks(report(sbom_with("example.org/a@v1.0.0")))["PS.3.2"]
    assert f"The release has a file that is named like an SBOM: r.cdx.json {TODAY}." in said
    assert f"1 of 1 Go component in the SBOM has the version in go.mod {TODAY}." in said
    assert said.endswith(f"Found and cross-checked. {NO_SBOM_PROOF}")


def test_an_unread_lockfile_beside_one_that_agrees_is_only_found(report):
    def change(routes):
        fakes.add_files(routes, {
            "go.mod": "module github.com/o/r\n\nrequire example.org/a v1.0.0\n", "package-lock.json": "<<<<<<< HEAD",
        })
        parts = [{"purl": "pkg:golang/example.org/a@v1.0.0"}, {"purl": "pkg:npm/x@2.0.0"}]
        fakes.add_release_texts(routes, {"r.cdx.json": json.dumps({"bomFormat": "CycloneDX", "components": parts})})

    said = tasks(report(change))["PS.3.2"]
    assert (
        "1 of 1 Go component in the SBOM has the version in go.mod. Evgraph did not compare 1 npm component in the "
        f"SBOM, because it did not read package-lock.json {TODAY}."
    ) in said
    assert said.endswith(f"Found only. {NO_SBOM_PROOF}")


def test_an_sbom_that_disagrees_with_the_lockfile_is_only_found(report):
    said = tasks(report(sbom_with("example.org/a@v2.0.0")))["PS.3.2"]
    assert "named like an SBOM: r.cdx.json" in said
    assert f"0 of 1 Go component in the SBOM has the version in go.mod; not so: example.org/a v2.0.0 {TODAY}." in said
    assert said.endswith(f"Found only. {NO_SBOM_PROOF}")


def owned_change(owner):
    """A pull request that bob approved, with one file that CODEOWNERS gives to somebody."""

    def change(routes):
        fakes.add_files(routes, {"CODEOWNERS": f"* {owner}\n"})
        fakes.add_pull(routes, 7, ["a"], reviews=[fakes.review(1, "bob")])
        routes["pullRequest:7"]["files"] = {"totalCount": 1, "nodes": [{"path": "src/a.py"}]}

    return change


OWNED = (
    "For files in 1 pull request with an approval that counts, "
    "CODEOWNERS names owners but not the author's account."
)


def test_an_approval_by_a_code_owner_is_cross_checked(report):
    said = tasks(report(owned_change("@bob")))["PO.2.1"]
    assert f"{OWNED} Evgraph counted approvals by named owners of all these files." in said
    assert said.endswith(f"Found and cross-checked. {NO_ROLE_PROOF}")


def test_an_approval_by_somebody_else_leaves_the_owners_only_found(report):
    said = tasks(report(owned_change("@dave")))["PO.2.1"]
    assert f"{OWNED} For some of these files in #7, evgraph counted no approval by a named owner." in said
    assert said.endswith(f"Found only. {NO_ROLE_PROOF}")


def test_a_team_as_code_owner_is_not_cross_checked(report):
    said = tasks(report(owned_change("@o/team")))["PO.2.1"]
    assert "in pull request #7: CODEOWNERS names teams, whose members evgraph did not look up." in said
    assert said.endswith(f"Found only. {NO_ROLE_PROOF}")


def package(routes):
    fakes.add_files(routes, {"pyproject.toml": '[project]\nname = "x"\nversion = "1.1.0"\n'})


@pytest.fixture
def pypi(monkeypatch):
    """Stands for PyPI, which has x 1.1.0 with provenance that names the given repository."""

    def use(repo):
        routes = site_fakes.pypi_routes("x", {"x-1.1.0.tar.gz": site_fakes.github(repo)}, "1.1.0")
        opener = site_fakes.SiteOpener(routes)
        monkeypatch.setattr(_package_sites, "build_opener", lambda: opener)
        return opener

    return use


def test_package_sites_are_not_asked_by_default(report, pypi):
    opener = pypi("o/r")
    said = tasks(report(package))
    for task_id in ("PS.2.1", "PS.3.2"):
        assert "PyPI and npm were not checked. The option --package-sites switches this on." in said[task_id]
        assert "cross-checked" not in said[task_id]
        assert said[task_id].endswith("Reason: not there; did not look.")
    assert opener.requests == []


def test_provenance_on_a_package_site_is_under_both_tasks(report, pypi):
    pypi("o/r")
    said = tasks(report(package, package_sites=True))
    for task_id in ("PS.2.1", "PS.3.2"):
        named = "PyPI lists provenance for x 1.1.0 that names this repository, for 1 of 1 file"
        assert f"{named} {TODAY}." in said[task_id]
        assert "Found and cross-checked." in said[task_id]


def test_provenance_that_names_another_repository_is_not_cross_checked(report, pypi):
    pypi("a/b")
    said = tasks(report(package, package_sites=True))
    for task_id in ("PS.2.1", "PS.3.2"):
        assert f"PyPI lists provenance for x 1.1.0 that names a/b, not o/r {TODAY}." in said[task_id]
        assert "cross-checked" not in said[task_id]
