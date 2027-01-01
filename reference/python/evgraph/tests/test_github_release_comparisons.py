"""The records that documents are compared with, and one lookup for each comparison."""

import json
from types import SimpleNamespace

import pytest

from evgraph.adapters import _code_owners, _package_sites
from evgraph.adapters._github_client import GitHubError, GitHubNotFound
from evgraph.adapters._github_files import FoundFile
from evgraph.adapters.github_release import GitHubReleaseAdapter, GitHubReleaseSource, _sbom_attributes
from evgraph_core import AdapterError, graph_to_dict
from github_fakes import (
    BY_INTEGRATION,
    OWNER,
    POLICY,
    FakeClient,
    actor,
    add_files,
    add_pull,
    add_release_files,
    add_release_texts,
    blob,
    blob_id,
    commit,
    not_found,
    owner_repo,
    policy,
    range_routes,
    refused,
    review,
    sha,
)
from site_fakes import SiteOpener, github, npm_provenance, npm_routes, pypi_routes

A, B = "a" * 64, "b" * 64
LATE = "2026-01-11T00:00:00Z"
EARLY = "2026-01-05T00:00:00Z"
NAMED = "Use private vulnerability reporting."
PLACES = (
    "policy-comparison", "checksum-comparison", "sbom-comparison", "code-owner-comparison",
    "coding-standard-comparison", "decision-comparison", "package-sites",
)


def scanned(files=None, *, change=None, extended=True, **options):
    routes = range_routes([commit("a")])
    add_files(routes, files or {}, **options)
    if change:
        change(routes)
    client = FakeClient(routes)
    return GitHubReleaseAdapter().scan(client, GitHubReleaseSource("o/r", extended=extended)), client


def lookup(graph, place):
    return graph.node(f"lookup_{place}").attributes


def compared(place, files=None, **options):
    """The lookup without its place."""
    return {k: v for k, v in lookup(scanned(files, **options)[0], place).items() if k != "place"}


# --- security policy ---


def policy_of(files=None, **options):
    return compared("policy-comparison", files, **options)


def test_a_policy_of_the_repository():
    graph, _ = scanned({"SECURITY.md": NAMED})
    assert lookup(graph, "policy-comparison") == {
        "place": "policy-comparison", "result": "looked", "policies": 1, "says": "named", "path": "SECURITY.md",
        "repo": "o/r",
    }
    url = graph.node("lookup_policy-comparison").source["url"]
    assert url == f"https://github.com/o/r/blob/{sha('new')}/SECURITY.md"


def owner_policy(text, listing=POLICY):
    def change(routes):
        owner_repo(listing)(routes)
        routes[f"object:{sha('p')}"]["text"] = text

    return change


def test_the_policy_of_the_owner_is_compared():
    graph, _ = scanned(change=owner_policy(NAMED))
    assert lookup(graph, "policy-comparison") == {
        "place": "policy-comparison", "result": "looked", "policies": 1, "says": "named", "path": "SECURITY.md",
        "repo": "o/.github", "as_of": "scan",
    }
    source = graph.node("lookup_policy-comparison").source
    assert source == {"repo": "o/.github", "url": "https://github.com/o/.github/blob/HEAD/SECURITY.md"}


def test_a_relative_link_of_the_owner_may_lead_elsewhere():
    text = "Report it [here](../../security/advisories/new)."
    assert policy_of(change=owner_policy(text))["says"] == "unclear"
    assert policy_of({"SECURITY.md": text})["says"] == "named"


NO_POLICY = {"policies": 0, "says": None, "path": None, "repo": None}


def test_no_policy():
    assert policy_of() == {"result": "looked", **NO_POLICY, "as_of": "scan"}  # the owner's was looked for


@pytest.mark.parametrize("files", [{"SECURITY.md": ""}, {"src/SECURITY-POLICY.md": NAMED}], ids=["empty", "elsewhere"])
def test_what_is_no_policy_to_compare(files):
    found = policy_of(files)
    assert (found["result"], found["policies"]) == ("looked", 0)


def test_a_policy_that_was_not_read():
    link = {"links": {"SECURITY.md": "../x"}}
    assert policy_of(**link) == {"result": "did-not-look", **NO_POLICY}
    # The owner's repository was asked, but the policy there was not read: nothing was compared.
    listing = policy("SECURITY.md", mode="120000")
    assert policy_of(change=owner_policy(NAMED, listing)) == {"result": "did-not-look", **NO_POLICY}
    assert policy_of({"docs/a.md": f"# Security policy\n{NAMED}"}, **link)["result"] == "looked"
    other = policy_of({"docs/a.md": "# Security policy\nMail us."}, **link)
    assert (other["result"], other["policies"], other["says"]) == ("did-not-look", 1, None)


def test_the_clearest_policy_counts():
    unclear = "Private vulnerability reporting is not enabled."
    found = policy_of({".github/SECURITY.md": unclear, "SECURITY.md": NAMED})
    assert (found["policies"], found["says"], found["path"]) == (2, "named", "SECURITY.md")


def test_only_the_shown_text_below_the_heading_counts():
    assert policy_of({"docs/a.md": f"# Security policy\nMail us.\n# Other\n{NAMED}"})["says"] is None
    assert policy_of({"SECURITY.md": f"Mail us.\n<!-- {NAMED} -->\n"})["says"] is None


def test_what_a_policy_does_not_say():
    link = "https://github.com/o/r/security/advisories/new"
    for text in (f"Mail us.\n\n[//]: # ({NAMED})", f"Do not do this:\n\n```\n{link}\n```\n", f"~~{link}~~ Mail us."):
        assert policy_of({"SECURITY.md": text})["says"] is None, text
    assert policy_of({"SECURITY.adoc": f"////\n{NAMED}\n////\nMail us."})["says"] is None
    assert policy_of({"docs/a.md": f"# Security policy\n```\n{link}\n```\n"})["says"] is None


def test_an_unclear_policy_beside_one_that_was_not_read():
    found = policy_of({"docs/a.md": "# Security policy\nWe do not use private vulnerability reporting."},
                      links={"SECURITY.md": "../x"})
    assert (found["result"], found["says"]) == ("did-not-look", "unclear")


def test_a_refused_read_of_the_owner_is_as_of_today():
    found = policy_of(change=lambda routes: routes.update({OWNER: refused(BY_INTEGRATION)}))
    assert found == {"result": "looked", **NO_POLICY, "as_of": "scan"}


# --- checksum files ---


def checksums_of(texts=None, change=None):
    def with_files(routes):
        add_release_files(routes, "x.zip", "y.zip")  # whose digests are no SHA-256 of real length
        listed = routes["/repos/o/r/releases/1/assets"]
        listed[0]["digest"], listed[1]["digest"] = f"sha256:{A}", f"sha256:{B}"
        for value in (A, B):
            routes[f"/repos/o/r/attestations/sha256:{value}"] = not_found()
        add_release_texts(routes, texts or {})
        if change:
            change(routes)

    return compared("checksum-comparison", change=with_files)


def test_a_checksum_file_is_compared():
    assert checksums_of({"checksums.txt": f"{A}  x.zip\n{A}  y.zip\n{A}  gone.zip\n"}) == {
        "result": "looked", "files": 1, "read": 1, "agree": 1, "differ": ["y.zip"], "unknown": 1, "release_files": 3,
        "as_of": "scan",
    }


def test_a_file_that_differs_somewhere_does_not_agree():
    found = checksums_of({"x.zip.sha256": A, "sha256.sum": f"{B}  x.zip\n{B}  y.zip"})
    assert (found["files"], found["read"], found["agree"], found["differ"]) == (2, 2, 1, ["x.zip"])


def test_checksums_of_an_immutable_release_are_of_the_release():
    def change(routes):
        routes["/repos/o/r/releases/latest"]["immutable"] = True

    assert checksums_of(change=change)["as_of"] == "release"


def test_nothing_is_downloaded_without_a_checksum_file():
    graph, client = scanned(change=lambda routes: add_release_files(routes, "x.zip", "x.zip.sig"))
    assert not [route for route in client.requests if route.startswith("asset:")]
    assert lookup(graph, "checksum-comparison")["files"] == 0


@pytest.mark.parametrize("error", [refused(BY_INTEGRATION), not_found()], ids=["403", "404"])
def test_a_checksum_file_that_is_refused_is_not_read(error):
    found = checksums_of({"checksums.txt": f"{A}  x.zip"}, lambda routes: routes.update({"asset:3": error}))
    assert (found["result"], found["files"], found["read"], found["agree"]) == ("incomplete", 1, 0, 0)


@pytest.mark.parametrize("error", [
    GitHubError("slow down", status=403), GitHubError("slow down", status=429), GitHubError("answered 502", status=502),
    GitHubError("could not reach GitHub"),
], ids=["403", "429", "502", "network"])
def test_a_rate_limit_on_a_release_file_stops_the_report(error):
    with pytest.raises(AdapterError, match=str(error)):
        checksums_of({"checksums.txt": f"{A}  x.zip"}, lambda routes: routes.update({"asset:3": error}))


def test_a_release_file_that_was_cut_stops_the_report():
    with pytest.raises(AdapterError, match="Run the command again"):
        checksums_of({"checksums.txt": f"{A}  x.zip\n{A}  y.zip"}, lambda routes: routes.update({"asset:3": b"a"}))


@pytest.mark.parametrize("content", [
    b"\xff\xfea", f"{'c' * 128}  x.zip".encode(), b"", b"a" * 1_000_001,
], ids=["not-text", "sha-512", "empty", "too-large"])
def test_a_checksum_file_that_states_nothing_is_not_read(content):
    found = checksums_of({"checksums.txt": content})
    assert (found["result"], found["files"], found["read"]) == ("incomplete", 1, 0)


def test_a_checksum_file_of_the_largest_size_is_read():
    text = f"{A}  x.zip\n"
    assert checksums_of({"checksums.txt": text + "#" * (1_000_000 - len(text))})["read"] == 1


def test_a_release_file_that_lacks_one_byte_stops_the_report():
    text = f"{A}  x.zip\n"
    with pytest.raises(AdapterError, match="Run the command again"):
        checksums_of({"checksums.txt": text}, lambda routes: routes.update({"asset:3": text[:-1].encode()}))


@pytest.mark.parametrize("size", [0, 1_000_001])
def test_an_empty_or_large_checksum_file_is_not_downloaded(size):
    def change(routes):
        routes["asset:3"] = AssertionError("must not be asked")

    assert checksums_of({"checksums.txt": b"a" * size}, change)["read"] == 0


def test_a_file_larger_than_stated_is_not_read():
    found = checksums_of({"checksums.txt": f"{A}  x.zip"}, lambda r: r.update({"asset:3": b"a" * 900}))
    assert (found["result"], found["read"]) == ("incomplete", 0)


def test_more_than_thirty_checksum_files():
    def change(routes):
        add_release_texts(routes, {f"f{n}.sha256": f"{n:064x}" for n in range(31)})

    graph, client = scanned(change=change)
    assert len([route for route in client.requests if route.startswith("asset:")]) == 30
    found = lookup(graph, "checksum-comparison")
    assert (found["result"], found["files"], found["read"], found["unknown"]) == ("incomplete", 31, 30, 30)


# --- SBOM files and lockfiles ---


def cargo(**versions):
    return "".join(
        f'[[package]]\nname = "{name}"\nversion = "{version}"\nsource = "registry+x"\n\n'
        for name, version in versions.items()
    )


def sbom(*purls):
    return json.dumps({"bomFormat": "CycloneDX", "components": [{"purl": purl} for purl in purls]})


def sboms_of(files, texts, change=None, **options):
    """The lookup, and which release files and blobs were asked for."""

    def with_files(routes):
        add_release_texts(routes, texts)
        if change:
            change(routes)

    graph, client = scanned(files, change=with_files, **options)
    asked = [route for route in client.requests if route.startswith("asset:") or "/git/blobs/" in route]
    return {k: v for k, v in lookup(graph, "sbom-comparison").items() if k != "place"}, asked


LOCK = {"Cargo.lock": cargo(a="1.0.0", b="2.0.0")}
LOCK_BLOB = f"/repos/o/r/git/blobs/{blob_id('Cargo.lock')}"
ONE = {"app.cdx.json": sbom("pkg:cargo/a@1.0.0")}
NOTHING_COMPARED = {
    "locked": [], "unread_lockfiles": [], "refused_lockfiles": [], "languages": [], "unread_languages": [],
}


def test_an_sbom_is_compared():
    purls = ("pkg:cargo/a@1.0.0", "pkg:cargo/b@2.1.0", "pkg:cargo/c@1.0.0", "pkg:cargo/d", "pkg:npm/e@1.0.0")
    found, asked = sboms_of({**LOCK, "src/Cargo.lock": "", "docs/yarn.lock": ""}, {"app.cdx.json": sbom(*purls)})
    assert found == {
        "result": "looked", "files": 1, "read": 1, "locked": ["Cargo.lock"], "unread_lockfiles": [],
        "refused_lockfiles": [], "unread_languages": [], "languages": [{
            "language": "Rust", "lockfile": "Cargo.lock", "lockfiles": 2, "agree": 1, "other_version": 1,
            "not_locked": 1, "no_version": 1, "not_compared": 0, "examples": ["b 2.1.0", "c 1.0.0"],
        }], "as_of": "scan",
    }
    assert asked == [LOCK_BLOB, "asset:1"]


def test_all_sbom_files_are_put_together():
    texts = {"x.cdx.json": sbom("pkg:cargo/a@1.0.0"), "y.sbom": sbom("pkg:cargo/a@1.0.0", "pkg:cargo/b@2.0.0")}
    found, _ = sboms_of(LOCK, texts)
    assert (found["files"], found["read"], found["languages"][0]["agree"]) == (2, 2, 2)


def test_at_most_three_examples_and_other_versions_first():
    purls = [f"pkg:cargo/{name}@9.0.0" for name in ("0", "1", "2", "3", "a", "b")]
    (language,) = sboms_of(LOCK, {"app.cdx.json": sbom(*purls)})[0]["languages"]
    assert (language["other_version"], language["not_locked"]) == (2, 4)
    assert language["examples"] == ["a 9.0.0", "b 9.0.0", "0 9.0.0"]


def test_names_are_shown_as_the_sbom_writes_them():
    purls = ["pkg:npm/A%0Ab@1.0.0", "pkg:npm/%E2%80%8B@1.0.0", "pkg:npm/B@1.0.0"]
    found, _ = sboms_of({"package-lock.json": '{"packages": {}}'}, {"app.cdx.json": sbom(*purls)})
    assert found["languages"][0]["examples"] == ["A b 1.0.0", "B 1.0.0", "[no readable name] 1.0.0"]


def test_what_was_not_compared_is_counted():
    files = {"go.mod": "module m\nrequire x.org/a v1.0.0\nreplace x.org/b => ./b"}
    found, _ = sboms_of(files, {"a.cdx.json": sbom("pkg:golang/x.org/a@v1.0.0", "pkg:golang/x.org/b@v9.0.0")})
    assert (found["languages"][0]["agree"], found["languages"][0]["not_compared"]) == (1, 1)


@pytest.mark.parametrize("path", ["bun.lock", "bun.lockb", "web/bun.lock"])
def test_other_lockfiles_count_for_this_comparison_only(path):
    files = {"package-lock.json": '{"packages": {}}', path: "", "pylock.toml": "", "uv.lock": 'package = []'}
    texts = {"a.cdx.json": sbom("pkg:npm/a@1.0.0", "pkg:pypi/a@1")}
    graph, _ = scanned(files, change=lambda routes: add_release_texts(routes, texts))
    found = lookup(graph, "sbom-comparison")
    assert [each["lockfiles"] for each in found["languages"]] == [2, 2]
    assert found["unread_lockfiles"] == [*([path] if "/" not in path else []), "pylock.toml"]
    known = {n.attributes["path"] for n in graph.nodes if n.type == "File" and n.attributes["kind"] == "lockfile"}
    assert known == {"package-lock.json", "uv.lock"}


def test_the_names_of_unread_lockfiles_are_cleaned():
    snapshot = SimpleNamespace(result="incomplete", files=1, read=0, locked={}, lockfiles={}, compared=(),
                               unread_lockfiles=("jo@example.org", "a\x1b[31mb"), refused_lockfiles=(),
                               unread_languages=())
    assert _sbom_attributes(snapshot)["unread_lockfiles"] == ["[email removed]", "a[31mb"]


def test_languages_and_their_lockfiles():
    files = {
        **LOCK, "go.mod": "module m\nrequire x.org/a v1.0.0", "pdm.lock": "", "api/Pipfile.lock": "",
        "uv.lock": '[[package]]\nname = "a"\nversion = "2"\nsource = { registry = "x" }',
        "poetry.lock": cargo(a="1"), "yarn.lock": "", "go.sum": "",
    }
    found, asked = sboms_of(files, {"a.cdx.json": sbom("pkg:cargo/a@1.0.0", "pkg:pypi/a@1", "pkg:golang/x.org/a@v1.0.0")})
    assert [(each["language"], each["lockfile"], each["lockfiles"]) for each in found["languages"]] == [
        ("Rust", "Cargo.lock", 1), ("Go", "go.mod", 1), ("Python", "poetry.lock", 4)]
    assert found["locked"] == ["Cargo.lock", "go.mod", "poetry.lock"]
    assert found["unread_lockfiles"] == ["pdm.lock", "yarn.lock"]  # go.mod says what go.sum could say
    assert len(asked) == 5


def test_no_sbom_or_no_lockfile():
    nothing = {"result": "looked", "files": 0, "read": 0, **NOTHING_COMPARED, "as_of": "scan"}
    assert sboms_of({}, {}) == (nothing, [])
    assert sboms_of(LOCK, {"x.zip": ""}) == ({**nothing, "unread_lockfiles": ["Cargo.lock"]}, [])
    assert sboms_of({"src/Cargo.lock": ""}, ONE) == ({**nothing, "result": "incomplete", "files": 1}, [])


@pytest.mark.parametrize("files, change, refused_files", [
    ({"Cargo.lock": "x"}, None, []),
    ({"Cargo.lock": "x"}, lambda routes: routes.update({LOCK_BLOB: blob(b"\xff")}), []),
    (LOCK, lambda routes: routes.update({LOCK_BLOB: refused(BY_INTEGRATION)}), ["Cargo.lock"]),
    (LOCK, lambda routes: routes.update({LOCK_BLOB: not_found()}), ["Cargo.lock"]),
], ids=["form", "no-text", "403", "404"])
def test_a_lockfile_that_was_not_read(files, change, refused_files):
    found, asked = sboms_of(files, ONE, change)
    assert found == {"result": "incomplete", "files": 1, "read": 0, **NOTHING_COMPARED,
                     "unread_lockfiles": ["Cargo.lock"], "refused_lockfiles": refused_files, "as_of": "scan"}
    assert asked == [LOCK_BLOB]


def test_a_lockfile_that_evgraph_does_not_ask_for():
    entry = {"path": "Cargo.lock", "mode": "100644", "type": "blob", "sha": sha("x"), "size": 10_000_001}
    for options in ({"links": {"Cargo.lock": "x"}}, {"extra": [entry]}, {"files": {"yarn.lock": ""}}):
        found, asked = sboms_of(options.pop("files", {}), ONE, **options)
        assert (len(found["unread_lockfiles"]), asked) == (1, [])


GO = {"go.mod": "module m\nrequire x.org/a v1.0.0"}
MERGE = '<<<<<<< HEAD\n{"packages": {}}\n>>>>>>> x\n'
NPM_BLOB = f"/repos/o/r/git/blobs/{blob_id('package-lock.json')}"
GO_AND_NPM = {"a.cdx.json": sbom("pkg:golang/x.org/a@v1.0.0", "pkg:npm/x@2.0.0", "pkg:npm/X@2.0.0", "pkg:npm/y")}
UNREAD_NPM = [{"language": "npm", "lockfiles": ["package-lock.json"], "components": 1, "no_version": 1}]


@pytest.mark.parametrize("lockfile, options, refused_files", [
    ({"package-lock.json": MERGE}, {}, []),
    ({}, {"links": {"package-lock.json": "x"}}, []),
    ({}, {"extra": [{"path": "package-lock.json", "mode": "100644", "type": "blob", "sha": sha("x"),
                     "size": 10_000_001}]}, []),
    ({"package-lock.json": '{"packages": {}}'},
     {"change": lambda routes: routes.update({NPM_BLOB: refused(BY_INTEGRATION)})}, ["package-lock.json"]),
], ids=["form", "link", "size", "403"])
def test_an_unread_lockfile_beside_one_that_agrees_is_recorded(lockfile, options, refused_files):
    found, _ = sboms_of({**GO, **lockfile}, GO_AND_NPM, **options)
    assert [(each["language"], each["agree"]) for each in found["languages"]] == [("Go", 1)]
    assert found["unread_languages"] == UNREAD_NPM
    assert found["refused_lockfiles"] == refused_files


def test_an_unread_lockfile_without_components_of_its_language_changes_nothing():
    files = {**GO, "package-lock.json": MERGE}
    for purls, own in (((), None), (("pkg:npm/me@1.0.0",), "pkg:npm/me@1.0.0")):  # the project itself is left out
        text = json.dumps({
            "bomFormat": "CycloneDX", "metadata": {"component": {"purl": own}},
            "components": [{"purl": purl} for purl in ("pkg:golang/x.org/a@v1.0.0", *purls)],
        })
        found, _ = sboms_of(files, {"a.cdx.json": text})
        assert (found["unread_lockfiles"], found["unread_languages"]) == (["package-lock.json"], [])


def test_lockfiles_that_evgraph_never_reads_have_no_entry():
    found, _ = sboms_of({**GO, "yarn.lock": "", "pnpm-lock.yaml": ""}, GO_AND_NPM)
    assert (found["unread_lockfiles"], found["unread_languages"]) == (["pnpm-lock.yaml", "yarn.lock"], [])


NPM_LOCK = json.dumps({"packages": {"node_modules/a": {"version": "1.0.0"}}})


@pytest.mark.parametrize("files, purl, language, used, unread", [
    ({"npm-shrinkwrap.json": MERGE, "package-lock.json": NPM_LOCK}, "pkg:npm/a@1.0.0", "npm", "package-lock.json",
     "npm-shrinkwrap.json"),
    ({"poetry.lock": "x", "uv.lock": cargo(a="1.0.0").replace('"registry+x"', '{ registry = "x" }')},
     "pkg:pypi/a@1.0.0", "Python", "uv.lock", "poetry.lock"),
    ({"poetry.lock": cargo(a="1.0.0").replace('source = "registry+x"\n', ""), "uv.lock": "x"},
     "pkg:pypi/a@1.0.0", "Python", "poetry.lock", "uv.lock"),
])
def test_the_unread_one_of_two_lockfiles_of_a_language_is_recorded(files, purl, language, used, unread):
    found, _ = sboms_of(files, {"a.cdx.json": sbom(purl)})
    assert [(each["lockfile"], each["agree"]) for each in found["languages"]] == [(used, 1)]
    assert found["unread_languages"] == [
        {"language": language, "lockfiles": [unread], "components": 1, "no_version": 0}]


def test_an_unread_lockfile_beside_one_that_leaves_all_components_out_changes_nothing():
    """The other lockfile shows that the only npm component is a member of the workspace."""
    lock = json.dumps({"packages": {"": {"workspaces": ["packages/*"]}, "packages/a": {"name": "a"}}})
    files = {**GO, "npm-shrinkwrap.json": MERGE, "package-lock.json": lock}
    found, _ = sboms_of(files, {"a.cdx.json": sbom("pkg:golang/x.org/a@v1.0.0", "pkg:npm/a@1.0.0")})
    assert found["locked"] == ["go.mod", "package-lock.json"]
    assert found["unread_languages"] == []


def test_two_unread_lockfiles_of_a_language():
    files = {**GO, "npm-shrinkwrap.json": MERGE, "package-lock.json": MERGE}
    (language,) = sboms_of(files, GO_AND_NPM)[0]["unread_languages"]
    assert language["lockfiles"] == ["npm-shrinkwrap.json", "package-lock.json"]


@pytest.mark.parametrize("error", [GitHubError("slow down", status=429), GitHubError("could not reach GitHub")])
def test_another_error_of_a_lockfile_stops_the_report(error):
    with pytest.raises(AdapterError, match=str(error)):
        sboms_of(LOCK, ONE, lambda routes: routes.update({LOCK_BLOB: error}))


def test_a_lockfile_that_came_in_part_stops_the_report():
    with pytest.raises(AdapterError, match="unexpected answer"):
        sboms_of(LOCK, ONE, lambda routes: routes[LOCK_BLOB].update(size=9999))


def test_a_lockfile_above_512_kb_is_read():
    text = cargo(a="1.0.0") + "# more\n" * 100_000
    assert sboms_of({"Cargo.lock": text}, ONE)[0]["languages"][0]["agree"] == 1


@pytest.mark.parametrize("content", ["<bom/>", b"\xff", b""], ids=["form", "no-text", "empty"])
def test_an_sbom_that_was_not_read(content):
    found, _ = sboms_of(LOCK, {**ONE, "b.cdx.json": content})
    assert (found["result"], found["files"], found["read"], found["languages"][0]["agree"]) == ("incomplete", 2, 1, 1)


@pytest.mark.parametrize("error", [refused(BY_INTEGRATION), not_found()], ids=["403", "404"])
def test_an_sbom_that_is_refused_is_not_read(error):
    found, _ = sboms_of(LOCK, ONE, lambda routes: routes.update({"asset:1": error}))
    assert (found["result"], found["locked"], found["read"]) == ("incomplete", ["Cargo.lock"], 0)


def test_an_sbom_that_was_cut_stops_the_report():
    with pytest.raises(AdapterError, match="of an SBOM file. Run the command again"):
        sboms_of(LOCK, ONE, lambda routes: routes.update({"asset:1": b"{"}))


def with_sizes(*sizes):
    """SBOM files whose stated size is another one. They are read as empty objects."""

    def change(routes):
        for number, size in enumerate(sizes, 1):
            routes["/repos/o/r/releases/1/assets"][number - 1]["size"] = size
            routes[f"asset:{number}"] = b"{}".ljust(size)

    return change


def test_a_large_sbom_and_the_total_limit():
    mega = 1_000_000
    sizes = [10 * mega, 10 * mega + 1, 10 * mega, 10 * mega, 9 * mega, 2 * mega, mega]
    found, asked = sboms_of(LOCK, {f"{n}.cdx.json": f"{n}" for n in range(7)}, with_sizes(*sizes))
    assert asked == [LOCK_BLOB, "asset:1", "asset:3", "asset:4", "asset:5", "asset:7"]
    assert (found["result"], found["files"]) == ("incomplete", 7)


def test_more_than_twenty_sbom_files():
    texts = {f"{n}.cdx.json": sbom(f"pkg:cargo/a{n}@1.0.0") for n in range(21)}
    found, asked = sboms_of(LOCK, texts)
    assert (found["result"], found["files"], found["read"], len(asked)) == ("incomplete", 21, 20, 21)


@pytest.mark.parametrize("name, content", [("app.cdx.xml", "<bom/>"), ("app.cdx.json", b"a" * 10_000_001)])
def test_without_an_sbom_to_read_no_lockfile_is_asked_for(name, content):
    found, asked = sboms_of(LOCK, {name: content})
    assert found == {"result": "did-not-look", "files": 1, "read": 0, **NOTHING_COMPARED, "unread_lockfiles": ["Cargo.lock"]}
    assert asked == []


def test_an_sbom_of_an_immutable_release_is_of_the_release():
    def change(routes):
        routes["/repos/o/r/releases/latest"]["immutable"] = True

    assert sboms_of(LOCK, ONE, change)[0]["as_of"] == "release"


# --- code owners ---

OWNERS = "/src/ @bob @o/team\n/docs/ @carol\n/own/ @Alice\n/mail/ jo@example.org\n/free/\n"
FILES_READ = "files(first: 100) { totalCount"


def changed(*paths, total=None):
    """The files of a pull request as GitHub lists them."""
    return {"totalCount": len(paths) if total is None else total, "nodes": [{"path": path} for path in paths]}


def owned(pulls, text=OWNERS, *, change=None, at="CODEOWNERS", **options):
    """The lookup and the queries for files. `pulls` maps a number to its files and its reviews."""

    def add(routes):
        for number, (files, reviews) in pulls.items():
            add_pull(routes, number, [f"c{number}"], reviews=reviews)
            routes[f"pullRequest:{number}"]["files"] = files
        if change:
            change(routes)

    routes = range_routes([commit(f"c{number}") for number in pulls])
    add_files(routes, {} if text is None else {at: text}, **options)
    add(routes)
    client = FakeClient(routes)
    graph = GitHubReleaseAdapter().scan(client, GitHubReleaseSource("o/r", extended=True))
    asked = [query for query in client.queries if FILES_READ in query]
    return {k: v for k, v in lookup(graph, "code-owner-comparison").items() if k != "place"}, asked


def group(*reviewers, files=1, teams=False, email_addresses=False, author_is_owner=False):
    return {"files": files, "teams": teams, "email_addresses": email_addresses, "author_is_owner": author_is_owner,
            "reviewers": list(reviewers)}


def test_the_owners_of_the_files_of_a_pull_request():
    files = changed("src/a", "src/b", "docs/a", "own/a", "mail/a", "free/a", "other")
    found, asked = owned({7: (files, [review(1, "Bob"), review(2, "dave"), review(3, "Bob", "COMMENTED")])})
    assert found == {"result": "looked", "path": "CODEOWNERS", "pulls": [{
        "number": 7, "files_shown": True, "complete": True,
        "groups": [group("Bob", files=2, teams=True), group(), group(author_is_owner=True), group(email_addresses=True)],
    }]}
    assert len(asked) == 1


def test_owners_who_did_not_review_are_not_in_the_graph():
    routes = range_routes([commit("a")])
    add_files(routes, {"CODEOWNERS": "* @bob @zanzibar @o/zanzibar zanzibar@example.org"})
    add_pull(routes, 7, ["a"], reviews=[review(1)])
    routes["pullRequest:7"]["files"] = changed("x")
    client = FakeClient(routes)
    graph = GitHubReleaseAdapter().scan(client, GitHubReleaseSource("o/r", extended=True))
    assert lookup(graph, "code-owner-comparison")["pulls"][0]["groups"][0]["reviewers"] == ["bob"]
    text = json.dumps(graph_to_dict(graph))
    assert "zanzibar" not in text and "example.org" not in text


def test_the_text_of_the_owners_file_is_not_printed():
    found = FoundFile("code-owners", "CODEOWNERS", "found", "repository", text="zanzibar")
    assert "zanzibar" not in repr(found)


def test_no_request_without_owners_or_approvals():
    approved = {7: (changed("src/a"), [review(1)])}
    nothing = {"result": "looked", "path": "CODEOWNERS", "pulls": []}
    assert owned({7: (changed("src/a"), [review(1, state="COMMENTED")])}) == (nothing, [])
    for text in ("# nobody", "/src/", "/src/ bob @carol", "[src] @bob", "/src#/ @bob"):
        assert owned(approved, text) == (nothing, [])
    assert owned(approved, None) == ({**nothing, "path": None}, [])


def test_the_owners_file_was_not_read():
    approved = {7: (changed("src/a"), [review(1)])}
    unread = {"result": "did-not-look", "path": "CODEOWNERS", "pulls": []}
    assert owned(approved, None, links={"CODEOWNERS": "x"}) == (unread, [])
    assert owned(approved, "* @bob\n" * 5_001) == (unread, [])
    # GitHub uses the first of these files, also if evgraph cannot read it.
    found, _ = owned(approved, links={".github/CODEOWNERS": "../x"})
    assert found == {**unread, "path": ".github/CODEOWNERS"}


def test_twenty_pull_requests_in_one_query():
    found, asked = owned({number: (changed("src/a"), [review(number)]) for number in range(1, 42)})
    assert sorted(query.count("pullRequest(") for query in asked) == [1, 20, 20]
    assert [pull["number"] for pull in found["pulls"]] == list(range(1, 42))


@pytest.mark.parametrize("files", [None, changed()], ids=["no-list", "empty-list"])
def test_a_list_of_files_that_github_did_not_show(files):
    found, _ = owned({7: (files, [review(1)]), 8: (changed("docs/a"), [review(2)])})
    assert found["result"] == "incomplete"
    assert found["pulls"] == [
        {"number": 7, "files_shown": False, "complete": False, "groups": []},
        {"number": 8, "files_shown": True, "complete": True, "groups": [group()]},
    ]


def test_a_cut_list_of_files():
    found, _ = owned({7: (changed("docs/a", total=101), [review(1)])})
    assert found == {"result": "incomplete", "path": "CODEOWNERS", "pulls": [
        {"number": 7, "files_shown": True, "complete": False, "groups": [group()]}]}


def test_files_beyond_the_limit_of_work_were_not_compared(monkeypatch):
    monkeypatch.setattr(_code_owners, "MAX_STEPS", 8)
    found, _ = owned({7: (changed("src/a", "docs/a", "docs/b", "docs/c", "docs/d"), [review(1)])})
    assert not found["pulls"][0]["complete"] and found["pulls"][0]["files_shown"]
    assert 0 < sum(each["files"] for each in found["pulls"][0]["groups"]) < 5


def test_a_file_under_a_line_that_evgraph_cannot_read_was_not_compared():
    found, _ = owned({7: (changed("src/a", "docs/a"), [review(1)])}, "* @bob\n!x @bob\n/docs/ @bob")
    assert found["result"] == "incomplete"
    assert found["pulls"] == [{"number": 7, "files_shown": True, "complete": False, "groups": [group("bob")]}]


class RefusesFiles(FakeClient):
    """Answers the queries for the files of pull requests with an error."""

    def __init__(self, routes, error):
        super().__init__(routes)
        self.error = error

    def graphql(self, query, variables):
        if FILES_READ in query:
            raise self.error
        return super().graphql(query, variables)


def without_files(error):
    routes = range_routes([commit("a")])
    add_files(routes, {"CODEOWNERS": OWNERS})
    add_pull(routes, 7, ["a"], reviews=[review(1)])
    graph = GitHubReleaseAdapter().scan(RefusesFiles(routes, error), GitHubReleaseSource("o/r", extended=True))
    return lookup(graph, "code-owner-comparison")


@pytest.mark.parametrize("error", [refused(BY_INTEGRATION), not_found()], ids=["403", "404"])
def test_a_refused_read_of_the_files(error):
    found = without_files(error)
    assert found["result"] == "incomplete"
    assert found["pulls"] == [{"number": 7, "files_shown": False, "complete": False, "groups": []}]


@pytest.mark.parametrize("error", [
    GitHubError("slow down", status=429), GitHubError("could not reach GitHub"), GitHubNotFound("no such pull request"),
])
def test_another_error_of_the_files_stops_the_report(error):
    with pytest.raises(AdapterError, match=str(error)):
        without_files(error)


def test_an_unexpected_list_of_files_stops_the_report():
    with pytest.raises(AdapterError, match="unexpected answer"):
        owned({7: ({"totalCount": 1}, [review(1)])})


def test_a_pull_request_without_a_known_author():
    def change(routes):
        routes["pullRequest:7"]["author"] = actor(None)

    found, _ = owned({7: (changed("own/a"), [review(1)])}, change=change)
    assert found["pulls"][0]["groups"] == [group()]


# --- coding standards ---


def test_each_standard_has_its_own_tools():
    found = compared("coding-standard-comparison", {
        "docs/a.md": "# Secure coding\nWe run CodeQL and Semgrep.\n# Other\nBandit",
        "docs/b.md": "# Secure coding\nCodeQL",
    })
    assert found == {
        "result": "looked", "standards": 2,
        "tools": [["CodeQL", "docs/a.md"], ["Semgrep", "docs/a.md"], ["CodeQL", "docs/b.md"]],
    }


def test_no_standard_and_one_that_was_not_read():
    def standard(files=None, **options):
        return compared("coding-standard-comparison", files, **options)

    link = {"links": {"docs/secure-coding.md": "../../x"}}
    assert standard() == {"result": "looked", "standards": 0, "tools": []}
    assert standard(**link) == {"result": "did-not-look", "standards": 0, "tools": []}
    assert standard({"docs/a.md": "# Secure coding\nCodeQL"}, **link)["result"] == "looked"
    assert standard({"docs/a.md": "# Secure coding\nBe careful."}, **link)["result"] == "did-not-look"


# --- decision records ---

RECORD = "docs/adr/1.md"


def record(*numbers, text=""):
    links = "\n".join(f"- https://github.com/o/r/pull/{number}" for number in numbers)
    return f"# Security of tokens\nWhy.\n# Links\n{links}\n{text}"


def change_of(*paths, merged=EARLY, total=None):
    nodes = [{"path": path} for path in paths]
    return {"mergedAt": merged, "files": {"totalCount": len(nodes) if total is None else total, "nodes": nodes}}


def decisions(files, pulls):
    def change(routes):
        routes.update({f"pullRequest:{number}": answer for number, answer in pulls.items()})

    return compared("decision-comparison", files, change=change)


EMPTY = {
    "result": "looked", "records": 1, "linked": 1, "merged": [], "not_merged": [], "only_record": [], "not_shown": 0,
}


def test_a_merged_change():
    # The link stands under another heading than the one that names the record.
    assert decisions({RECORD: record(7)}, {7: change_of("src/a.py", RECORD)}) == {**EMPTY, "merged": [[7, RECORD]]}


def test_a_number_counts_for_each_record():
    found = decisions(
        {RECORD: record(7, 8), "docs/adr/2.md": record(7)}, {7: change_of("a"), 8: change_of("a", merged=None)}
    )
    assert found == {**EMPTY, "records": 2, "linked": 2, "merged": [[7, RECORD], [7, "docs/adr/2.md"]],
                     "not_merged": [[8, RECORD]]}


def test_a_pull_request_that_only_added_the_record():
    assert decisions({RECORD: record(7)}, {7: change_of(RECORD)}) == {**EMPTY, "only_record": [[7, RECORD]]}


def test_a_merge_after_the_release_does_not_count():
    assert decisions({RECORD: record(7)}, {7: change_of("a", merged=LATE)}) == {**EMPTY, "not_merged": [[7, RECORD]]}


def test_a_merge_at_the_time_of_the_release_counts():
    def change(routes):
        routes["pullRequest:7"] = change_of("a", merged=routes["/repos/o/r/releases/latest"]["published_at"])

    assert compared("decision-comparison", {RECORD: record(7)}, change=change)["merged"] == [[7, RECORD]]


def test_an_unknown_number_and_an_issue_are_left_out():
    missing = GitHubNotFound("Could not resolve to a PullRequest")
    assert decisions({RECORD: record(7, 8)}, {7: missing, 8: None}) == {**EMPTY, "linked": 2}


@pytest.mark.parametrize("answer", [
    refused(BY_INTEGRATION), not_found(), {"mergedAt": EARLY, "files": None}, change_of(), change_of(RECORD, total=2),
], ids=["403", "404", "no-list", "empty-list", "cut-list"])
def test_a_change_that_github_did_not_show(answer):
    assert decisions({RECORD: record(7)}, {7: answer}) == {**EMPTY, "not_shown": 1}


def test_a_cut_list_with_another_file_is_enough():
    assert decisions({RECORD: record(7)}, {7: change_of("a", total=200)})["merged"] == [[7, RECORD]]


@pytest.mark.parametrize("error", [GitHubError("slow down", status=429), GitHubError("could not reach GitHub")])
def test_another_error_of_a_linked_number_stops_the_report(error):
    with pytest.raises(AdapterError, match=str(error)):
        decisions({RECORD: record(7)}, {7: error})


def test_more_than_twenty_links():
    def change(routes):
        routes.update({f"pullRequest:{number}": change_of("a", merged=None) for number in range(1, 21)})

    graph, client = scanned({RECORD: record(*range(1, 26))}, change=change)
    asked = [query for query in client.queries if "mergedAt files" in query]
    assert len(asked) == 20 and all(query.count("pullRequest(") == 1 for query in asked)
    found = lookup(graph, "decision-comparison")
    assert (found["result"], found["linked"], len(found["not_merged"])) == ("incomplete", 25, 20)


def test_twenty_links_are_all_looked_up():
    pulls = {number: change_of("a", merged=None) for number in range(1, 21)}
    found = decisions({RECORD: record(*pulls)}, pulls)
    assert (found["result"], found["linked"]) == ("looked", 20)


def test_more_than_twenty_links_and_a_merged_change():
    pulls = {number: change_of("a", merged=EARLY if number == 1 else None) for number in range(1, 21)}
    found = decisions({RECORD: record(*range(1, 26))}, pulls)
    assert (found["result"], found["merged"]) == ("incomplete", [[1, RECORD]])


def test_no_record():
    assert decisions({"docs/a.md": record(7)}, {}) == {**EMPTY, "records": 0, "linked": 0}


# --- all of them ---


def test_no_email_address_from_these_documents():
    address = "jo@example.org"
    files = {
        f"docs/adr/{address}.md": record(7, text=address),
        f"docs/{address}/a.md": f"# Security policy\n{NAMED} Or {address}.\n# Secure coding\nCodeQL {address}",
        "package-lock.json": '{"packages": {}}', "uv.lock": "package = []",
    }

    def change(routes):
        add_release_texts(routes, {
            f"{address}.zip": "x", "checksums.txt": f"{A}  {address}.zip",
            "sbom.json": sbom("pkg:npm/jo%40example.org@1.0.0", "pkg:pypi/jo%40example.org@1.0", "pkg:pypi/Jo_%40example.org@2"),
        })
        routes["pullRequest:7"] = change_of("a")

    graph, _ = scanned(files, change=change)
    assert "example.org" not in json.dumps([graph.node(f"lookup_{place}").attributes for place in PLACES])
    assert lookup(graph, "checksum-comparison")["differ"] == ["[email removed]"]
    assert lookup(graph, "policy-comparison")["path"] == "[email removed]"
    examples = [each["examples"] for each in lookup(graph, "sbom-comparison")["languages"]]
    assert examples == [["[email removed] 1.0.0"], ["[email removed] 2", "[email removed] 1.0"]]
    assert "example.org" not in json.dumps(graph_to_dict(graph)) and "example-org" not in json.dumps(graph_to_dict(graph))


def test_the_text_of_a_document_stays_out_of_the_graph():
    word = "zanzibar"
    files = {
        "SECURITY.md": f"{NAMED} {word}",
        RECORD: record(text=word),
        "docs/a.md": f"# Secure coding\n{word}\n# Threat model\n{word}",
    }
    assert word not in json.dumps(graph_to_dict(scanned(files)[0]))


def test_without_a_framework_nothing_is_compared():
    def change(routes):
        add_release_texts(routes, {"checksums.txt": f"{A}  x.zip", **ONE})

    files = {RECORD: record(7), "SECURITY.md": NAMED, "CODEOWNERS": OWNERS, **LOCK}
    graph, client = scanned(files, change=change, extended=False)
    assert not {f"lookup_{place}" for place in PLACES} & {node.id for node in graph.nodes}
    extra = {"asset:1", "asset:2", LOCK_BLOB, "pullRequest:7", OWNER, "/repos/o/r/releases/1/assets"}
    assert not extra & set(client.requests)


# --- PyPI and npm ---

PYPROJECT = {"pyproject.toml": '[project]\nname = "x"\ndynamic = ["version"]\n'}
PACKAGE_JSON = {"package.json": '{"name": "@s/x", "version": "1.1.0"}'}


@pytest.fixture
def sites(monkeypatch):
    """Stands for PyPI and npm. Its routes can be changed."""
    opener = SiteOpener({
        **pypi_routes("x", {"x-1.1.0.tar.gz": github("o/r")}, "1.1.0"),
        **npm_routes("@s/x", npm_provenance("@s/x", "1.1.0", commit=sha("new")), version="1.1.0"),
    })
    monkeypatch.setattr(_package_sites, "build_opener", lambda: opener)
    return opener


def packages_of(files=None, *, on=True, change=None, **options):
    """The lookup, and what GitHub was asked."""
    routes = range_routes([commit("a")])
    add_files(routes, files or {}, **options)
    if change:
        change(routes)
    client = FakeClient(routes)
    graph = GitHubReleaseAdapter().scan(client, GitHubReleaseSource("o/r", extended=True, package_sites=on))
    return {k: v for k, v in lookup(graph, "package-sites").items() if k != "place"}, client.requests


def test_the_packages_of_the_release(sites):
    found, _ = packages_of(PYPROJECT | PACKAGE_JSON)
    assert (found["result"], found["unread_files"], found["as_of"]) == ("looked", [], "scan")
    assert found["files"] == ["package.json", "pyproject.toml"]
    npm, pypi = found["packages"]
    assert npm == {
        "site": "npm", "name": "@s/x", "version": "1.1.0", "result": "published", "repositories": ["o/r"],
        "other_origins": [], "commits": [sha("new")], "files": 1, "asked": 1, "with_provenance": 1, "all_read": True,
    }
    assert (pypi["site"], pypi["name"], pypi["repositories"], pypi["commits"]) == ("PyPI", "x", ["o/r"], [])
    assert {request.full_url for request in sites.requests} == set(sites.routes)


def test_no_site_is_asked_without_the_option(sites):
    found, asked = packages_of(PYPROJECT | PACKAGE_JSON, on=False)
    assert found == {"result": "did-not-look", "files": [], "unread_files": [], "packages": []}
    assert sites.requests == []
    assert not {f"object:{blob_id(path)}" for path in PYPROJECT | PACKAGE_JSON} & set(asked)


@pytest.mark.parametrize("files", [
    {}, {"reference/pyproject.toml": PYPROJECT["pyproject.toml"], "a/package.json": PACKAGE_JSON["package.json"]},
    {"package.json": '{"name": "x", "version": "9.9.9"}'}, {"pyproject.toml": "[tool.x]\n"},
])
def test_no_package_in_the_top_folder(sites, files):
    found, _ = packages_of(files)
    top = [path for path in files if "/" not in path]
    assert found == {"result": "looked", "files": top, "unread_files": [], "packages": []}
    assert sites.requests == []


def too_large(routes):
    for entry in routes[f"/repos/o/r/git/trees/{sha('new')}"]["tree"]:
        entry["size"] = 600_000


def text_of_package_json(answer):
    def change(routes):
        routes[f"object:{blob_id('package.json')}"] = answer

    return change


@pytest.mark.parametrize("files, options", [
    ({}, {"links": {"package.json": '{"name": "x", "version": "1.1.0"}'}}),
    (PACKAGE_JSON, {"change": too_large}),
    (PACKAGE_JSON, {"change": text_of_package_json({"text": "{}", "isTruncated": True})}),
    (PACKAGE_JSON, {"change": text_of_package_json({"text": None, "isTruncated": False})}),
    (PACKAGE_JSON, {"change": text_of_package_json(refused(BY_INTEGRATION))}),
    ({"package.json": "{"}, {}),
], ids=["link", "large", "cut", "binary", "refused", "form"])
def test_a_package_file_that_was_not_read(sites, files, options):
    found, _ = packages_of(files, **options)
    assert found == {
        "result": "incomplete", "files": ["package.json"], "unread_files": ["package.json"], "packages": []}
    assert sites.requests == []


def test_a_cut_listing_can_hide_a_package_file(sites):
    assert packages_of(PYPROJECT, truncated=True)[0]["result"] == "incomplete"
    assert packages_of(PYPROJECT | PACKAGE_JSON, truncated=True)[0]["result"] == "looked"


def test_no_email_address_of_a_publisher_enters_the_graph(sites):
    sites.routes.update(pypi_routes("x", {"x-1.1.0.tar.gz": {"kind": "Google", "email": "jo@example.com"}}, "1.1.0"))
    found, _ = packages_of(PYPROJECT)
    assert found["packages"][0]["other_origins"] == ["a Google account"]
    assert "example.com" not in json.dumps(found)


def test_an_error_of_a_site_stops_the_report_and_names_it(sites):
    for url in [url for url in sites.routes if "npmjs" in url]:
        sites.routes[url] = 500
    with pytest.raises(AdapterError, match="npm answered with status 500.*--package-sites"):
        packages_of(PYPROJECT | PACKAGE_JSON)


def test_a_plain_report_asks_no_site(sites):
    routes = range_routes([commit("a")])
    add_files(routes, PYPROJECT)
    source = GitHubReleaseSource("o/r", package_sites=True)
    graph = GitHubReleaseAdapter().scan(FakeClient(routes), source)
    assert sites.requests == [] and "lookup_package-sites" not in {node.id for node in graph.nodes}
