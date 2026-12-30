import json
import threading

import pytest

from evgraph.adapters._github_client import GitHubError
from evgraph.adapters.github_release import GitHubReleaseAdapter, GitHubReleaseSource
from evgraph.reporters.text_reporter import to_text
from evgraph_core import AdapterError, graph_to_dict
from github_fakes import (
    BY_INTEGRATION,
    OWNER,
    POLICY,
    FakeClient,
    add_files,
    add_history,
    add_pull,
    add_release_files,
    blob_id,
    commit,
    merge_commit,
    not_found,
    owner_repo,
    land,
    page,
    pull_commit,
    policy,
    range_routes,
    refused,
    review,
    sha,
    tree_entry,
)

TREE = f"/repos/o/r/git/trees/{sha('new')}"
LINK = "120000"


def scanned(files=None, *, release_files=(), change=None, client=FakeClient, **options):
    routes = range_routes([commit("a")])
    add_files(routes, files or {}, **options)
    add_release_files(routes, *release_files)
    if change:
        change(routes)
    client = client(routes)
    return GitHubReleaseAdapter().scan(client, GitHubReleaseSource("o/r", extended=True)), client


def file_nodes(graph):
    return [n for n in graph.nodes if n.type == "File"]


def files_of(graph):
    return {(n.attributes["kind"], n.attributes["path"], n.attributes["state"]) for n in file_nodes(graph)}


def place(graph, name):
    return next((n.attributes for n in graph.nodes if n.id == f"lookup_{name}"), None)


def test_files_at_the_tag():
    graph, _ = scanned(
        {
            "SECURITY.md": "# Threat model\nx",
            ".github/CODEOWNERS": "* @a @b",
            "uv.lock": "x",
            ".nvmrc": "v20.11.1",
            "lib/go.mod": "x",
            "src/a.c": "x",
        },
        release_files=["checksums.txt"],
    )
    assert files_of(graph) == {
        ("security-policy", "SECURITY.md", "found"),
        ("threat-model", "SECURITY.md", "found"),
        ("code-owners", ".github/CODEOWNERS", "found"),
        ("lockfile", "uv.lock", "found"),
        ("version-file", ".nvmrc", "found"),
        ("version-file", "lib/go.mod", "elsewhere"),
        ("checksum-file", "checksums.txt", "found"),
    }
    assert place(graph, "files") == {
        "place": "files",
        "result": "looked",
        "has_c_files": True,
        "unread_documents": 0,
        "unread_places": [],
        "test_folders": [],
        "test_folders_not_followed": [],
    }
    assert place(graph, "owner-security-policy") is None


def test_file_nodes():
    text = "# Threat model\nSee https://example.org/x\n"
    graph, _ = scanned(
        {"docs/a b.md": text, "docs/c.md": text, "go.mod": "toolchain go1.27.5", "CODEOWNERS": "* @a @b"},
        release_files=["a.sig"],
    )
    commit_page = f"https://github.com/o/r/blob/{sha('new')}"
    assert {n.id: (n.source["url"], n.attributes) for n in file_nodes(graph)} == {
        "file_code-owners_1": (
            f"{commit_page}/CODEOWNERS",
            {"kind": "code-owners", "path": "CODEOWNERS", "state": "found", "as_of": "release", "details": ["2"]},
        ),
        "file_threat-model_1": (
            f"{commit_page}/docs/a%20b.md",
            {
                "kind": "threat-model",
                "path": "docs/a b.md",
                "state": "found",
                "as_of": "release",
                "heading": "Threat model",
                "hosts": ["example.org"],
            },
        ),
        "file_threat-model_2": (
            f"{commit_page}/docs/c.md",
            {
                "kind": "threat-model",
                "path": "docs/c.md",
                "state": "found",
                "as_of": "release",
                "heading": "Threat model",
                "hosts": ["example.org"],
            },
        ),
        "file_version-file_1": (
            f"{commit_page}/go.mod",
            {
                "kind": "version-file",
                "path": "go.mod",
                "state": "found",
                "as_of": "release",
                "details": ["Go go1.27.5"],
            },
        ),
        "file_signature-file_1": (
            "https://github.com/o/r/releases/tag/v1.1.0",
            {"kind": "signature-file", "path": "a.sig", "state": "found", "as_of": "scan"},
        ),
    }
    linked = {e.target_id for e in graph.edges if (e.source_id, e.type) == ("release_v1.1.0", "HAS_FILE")}
    assert linked == {n.id for n in file_nodes(graph)}


def test_a_listing_that_was_cut_is_incomplete():
    graph, client = scanned({"README.md": "x"}, truncated=True)
    assert place(graph, "files")["result"] == "incomplete"
    assert place(graph, "owner-security-policy") is None
    assert OWNER not in client.requests


def test_a_listing_that_does_not_say_whether_it_was_cut_stops_the_report():
    with pytest.raises(AdapterError, match="unexpected answer"):
        scanned(change=lambda routes: routes.update({TREE: {"tree": []}}))


def submodule(path):
    return tree_entry(path, mode="160000", kind="commit", size=None)


def unread(graph):
    return place(graph, "files")["unread_documents"], place(graph, "files")["unread_places"]


@pytest.mark.parametrize("name", ["docs", "doc", ".github", "adr", "adrs", "decisions"])
def test_a_place_that_is_a_link_was_not_read(name):
    assert unread(scanned(extra=[submodule(name)])[0]) == (0, [name])
    assert unread(scanned(links={name: "../elsewhere"})[0]) == (0, [name])
    assert unread(scanned({"site/pages/a.md": "x"}, links={name: "site/pages"})[0]) == (0, [name])


@pytest.mark.parametrize("path, places", [
    ("docs/guide", ["docs/guide"]), ("docs/a/threat-model.md", ["docs/a/threat-model.md"]),
    ("adr/old", ["adr/old"]), ("decisions/x", ["decisions/x"]), ("docs/jo@example.org", ["[email removed]"]),
    ("vendor", []), (".github/actions", []), ("src/docs", []), ("SECURITY.md", []), ("Makefile", []),
    ("CODEOWNERS", []), ("uv.lock", []), ("lib/go.mod", []), ("lib/threat-model.md", []),
])
def test_a_submodule_is_a_folder(path, places):
    graph, _ = scanned(extra=[submodule(path)])
    assert unread(graph) == (0, places)
    assert files_of(graph) == set()
    assert "jo@" not in json.dumps(graph_to_dict(graph))


REAL = dict.fromkeys(["README.md", "docs/a.md", "docs/en/b.md", "src/model.md", "src/deep/c.md", "LICENSE"], "x")


@pytest.mark.parametrize("path, target, expected", [
    # Nothing is lost: the target was read, or is searched itself.
    ("CLAUDE.md", "README.md", (0, [])),
    ("docs/readme.md", "../README.md", (0, [])),
    ("docs/latest", "en", (0, [])),
    ("docs/LICENSE", "../LICENSE", (0, [])),
    ("doc", "docs", (0, [])),
    # A document that was not read.
    ("docs/model.md", "../src/model.md", (1, [])),
    ("MODEL.md", "src/model.md", (1, [])),
    ("docs/gone.md", "../gone.md", (1, [])),
    ("docs/a2.md", "/etc/a.md", (1, [])),
    ("docs/a2.md", "../../other/a.md", (1, [])),
    ("docs/a2.md", "", (1, [])),
    # A folder, or perhaps one.
    ("docs/src", "../src", (0, ["docs/src"])),
    ("docs/v1.2", "../src", (0, ["docs/v1.2"])),
    ("docs/gone", "../gone", (0, ["docs/gone"])),
    ("docs/away", "../../away", (0, ["docs/away"])),
    ("docs/top", "..", (0, ["docs/top"])),
    ("adr", "src/deep", (0, ["adr"])),
    # A link to a listed file hides no folder, and only files with headings can hide a document.
    ("docs/Makefile", "../src/deep/c.md", (0, [])),
    ("COPYING", "src/model.md", (0, [])),
    ("docs/v1.3", "../vendor/g", (0, ["docs/v1.3"])),  # no listed folder, whatever the name
    ("docs/a.txt", "../gone.txt", (0, ["docs/a.txt"])),
    ("docs/logo.png", "../src/logo.png", (0, ["docs/logo.png"])),
    ("COPYING", "/etc/x", (0, [])),  # not in a searched place as a folder
    ("source", "src", (0, [])),
    ("source.md", "src", (0, [])),
    # LICENSE was read, but not for headings.
    ("docs/license.rst", "../LICENSE", (1, [])),
    # Not in a searched place.
    ("lib/model.md", "../src/model.md", (0, [])),
])
def test_where_a_link_leads(path, target, expected):
    assert unread(scanned(REAL, links={path: target})[0]) == expected


@pytest.mark.parametrize("links, places", [
    ({"docs": "documentation", "documentation": "site/a"}, ["docs"]),
    ({"docs/guide": "../cur", "cur": "site/a"}, ["docs/guide"]),
    ({"docs/a": "b", "docs/b": "a"}, ["docs/a", "docs/b"]),
    ({"docs/a": "a"}, ["docs/a"]),
    ({"docs/a.txt": "../cur", "cur": "site/a/x.md"}, ["docs/a.txt"]),
])
def test_a_link_to_a_link_is_not_followed(links, places):
    assert unread(scanned({"site/a/x.md": "x"}, links=links)[0]) == (0, places)


@pytest.mark.parametrize("name", ["docs/v1.2", "docs/guide"])
def test_a_link_to_a_submodule_is_not_followed(name):
    assert unread(scanned(links={name: "../vendor/g"}, extra=[submodule("vendor/g")])[0]) == (0, [name])


@pytest.mark.parametrize("answer", [
    {"text": None, "isTruncated": False}, {"text": "../README.md", "isTruncated": True}])
def test_a_link_whose_target_did_not_come(answer):
    def change(routes):
        routes[f"object:{blob_id('docs/a2.md')}"] = answer

    assert unread(scanned(REAL, links={"docs/a2.md": "../README.md"}, change=change)[0]) == (1, [])


def test_links_after_the_first_2000_have_an_unknown_target():
    links = [f"docs/{number:04}.md" for number in range(2000)]
    same = {"text": "../README.md", "isTruncated": False}
    graph, _ = scanned(
        {"README.md": "x"},
        extra=[*(tree_entry(path, mode=LINK, blob=sha("same")) for path in links), tree_entry("docs/z.txt", mode=LINK)],
        change=lambda routes: routes.update({f"object:{sha('same')}": same}),
    )
    assert unread(graph) == (0, ["docs/z.txt"])


def test_a_document_that_was_not_read_counts_once():
    large = tree_entry("docs/big.md", size=512_001)
    assert unread(scanned(links={"BIG.md": "docs/big.md"}, extra=[large])[0]) == (1, [])


@pytest.mark.parametrize("ending, count", [
    (".md", 1), (".markdown", 1), (".RST", 1), (".txt", 0), (".adoc", 0), ("", 0)])
def test_only_files_with_headings_count_as_unread(ending, count):
    """The others are known by their name alone, so their text could not reveal a document."""
    paths = [f"docs/other{ending}", f"docs/threat-model{ending}"]
    matched = {("threat-model", paths[1], "not-opened")}
    graph, _ = scanned(extra=[tree_entry(path, size=512_001) for path in paths])
    assert (unread(graph), files_of(graph)) == ((2 * count, []), matched)
    for answer in ({"text": None, "isTruncated": False}, {"text": "x", "isTruncated": True}):
        graph, _ = scanned(
            dict.fromkeys(paths, "x"),
            change=lambda routes: routes.update({f"object:{blob_id(path)}": answer for path in paths}),
        )
        assert (unread(graph), files_of(graph)) == ((2 * count, []), matched)


def test_a_folder_is_no_link():
    graph, _ = scanned(extra=[tree_entry(name, mode="040000", kind="tree", size=None) for name in ("docs", "Makefile")])
    assert place(graph, "files")["unread_places"] == []
    assert files_of(graph) == set()


def test_a_large_document_was_not_read():
    graph, client = scanned(extra=[tree_entry("docs/big.md", size=512_001)])
    assert place(graph, "files")["unread_documents"] == 1
    assert f"object:{blob_id('docs/big.md')}" not in client.requests
    graph, _ = scanned({"docs/big.md": "x" * 512_000})
    assert place(graph, "files")["unread_documents"] == 0


@pytest.mark.parametrize("size", [512_001, None])
def test_an_unread_document_is_known_by_its_name(size):
    graph, _ = scanned(extra=[tree_entry("docs/threat-model.md", size=size)])
    assert files_of(graph) == {("threat-model", "docs/threat-model.md", "not-opened")}
    assert place(graph, "files")["unread_documents"] == 1


@pytest.mark.parametrize("answer", [
    {"text": None, "isTruncated": False}, {"text": "* @a\ntoolchain go1.27.5", "isTruncated": True}])
def test_files_whose_text_did_not_come_whole(answer):
    paths = ["docs/threat-model.md", "CODEOWNERS", "go.mod", "Makefile"]

    def change(routes):
        routes.update({f"object:{blob_id(path)}": answer for path in paths})

    graph, _ = scanned(dict.fromkeys(paths, "x"), change=change)
    assert files_of(graph) == {
        ("threat-model", "docs/threat-model.md", "not-opened"),
        ("code-owners", "CODEOWNERS", "not-opened"),
        ("version-file", "go.mod", "not-opened"),
        ("build-file", "Makefile", "not-opened"),
    }


PROJECT_FILES = {
    ("code-owners", "CODEOWNERS", "not-opened"),
    ("version-file", "go.mod", "not-opened"),
    ("build-file", "Makefile", "not-opened"),
}


def test_links_are_not_opened():
    links = dict.fromkeys(["SECURITY.md", "CODEOWNERS", "go.mod", "Makefile", "uv.lock"], "README.md")
    graph, _ = scanned({"README.md": "x"}, links={**links, "docs/threat-model.pdf": "../README.md"})
    assert files_of(graph) == PROJECT_FILES | {
        ("security-policy", "SECURITY.md", "not-opened"),
        ("threat-model", "docs/threat-model.pdf", "not-opened"),
        ("lockfile", "uv.lock", "not-opened"),
    }
    assert unread(graph) == (0, [])


def test_large_project_files_are_not_opened():
    names = ["CODEOWNERS", "go.mod", "Makefile", "uv.lock"]
    graph, _ = scanned(extra=[tree_entry(name, size=512_001) for name in names])
    assert files_of(graph) == PROJECT_FILES | {("lockfile", "uv.lock", "found")}


def test_build_and_version_files():
    graph, _ = scanned({
        "Makefile": "CFLAGS=-fPIE -pie -D_FORTIFY_SOURCE=3", "meson.build": "x", "lib/Makefile": "x",
        "a/yarn.lock": "x",
        "go.mod": "module x", ".nvmrc": "lts/*"})
    assert files_of(graph) == {
        ("build-file", "Makefile", "found"), ("build-file", "meson.build", "empty"),
        ("build-file", "lib/Makefile", "elsewhere"), ("lockfile", "a/yarn.lock", "elsewhere")}
    assert graph.node("file_build-file_1").attributes["details"] == ["-D_FORTIFY_SOURCE", "-fPIE -pie"]


def test_files_elsewhere_are_not_read():
    _, client = scanned({"lib/go.mod": "x", "lib/SECURITY.md": "x", "src/a.c": "x"})
    assert not any(route.startswith("object:") and route != f"object:{sha('a')}" for route in client.requests)


def test_document_elsewhere():
    assert files_of(scanned({"lib/threat-model.md": "x"})[0]) == {("threat-model", "lib/threat-model.md", "elsewhere")}


def test_the_first_owner_file_is_the_one_github_uses():
    graph, _ = scanned({"CODEOWNERS": "* @a @b", ".github/CODEOWNERS": "# none", "docs/CODEOWNERS": "* @c"})
    assert files_of(graph) == {("code-owners", ".github/CODEOWNERS", "empty")}
    assert files_of(scanned({".github/codeowners": "* @a"})[0]) == set()


def test_documents_after_the_first_2000_are_not_read():
    paths = [f"docs/{number:04}.md" for number in range(2000)]
    graph, client = scanned(extra=[
        tree_entry("docs/threat-model.md"), *(tree_entry(path, blob=sha("same")) for path in paths)],
        change=lambda routes: routes.update({f"object:{sha('same')}": {"text": "x", "isTruncated": False}}))
    assert place(graph, "files")["unread_documents"] == 1
    assert files_of(graph) == {("threat-model", "docs/threat-model.md", "not-opened")}
    assert client.requests.count(f"object:{sha('same')}") == 1  # one text, read once


def test_texts_are_read_in_small_queries():
    sizes = []
    lock = threading.Lock()

    class Client(FakeClient):
        def graphql(self, query, variables):
            answer = super().graphql(query, variables)["repository"]
            texts = [len(value["text"]) for value in answer.values() if "text" in value]
            if texts:
                with lock:
                    sizes.append((len(texts), sum(texts)))
            return {"repository": answer}

    files = {f"docs/{number:03}.md": "x" for number in range(101)}
    scanned(files, client=Client)
    assert sorted(sizes) == [(1, 1), (50, 50), (50, 50)]
    sizes.clear()
    scanned({f"docs/{number}.md": "x" * 400_000 for number in range(5)}, client=Client)
    assert sorted(sizes) == [(1, 400_000), (2, 800_000), (2, 800_000)]


def test_policy_of_the_owner_is_as_of_today():
    graph, _ = scanned(change=owner_repo(POLICY))
    (node,) = file_nodes(graph)
    assert (node.attributes["kind"], node.attributes["as_of"]) == ("security-policy", "scan")
    assert node.source == {"repo": "o/.github", "url": "https://github.com/o/.github/blob/HEAD/SECURITY.md"}
    assert place(graph, "owner-security-policy") == {
        "place": "owner-security-policy", "result": "looked", "as_of": "scan"}
    assert graph.node("lookup_owner-security-policy").source == {
        "repo": "o/.github", "url": "https://github.com/o/.github"}


@pytest.mark.parametrize("paths, used", [
    (["SECURITY.md", "docs/SECURITY.md", ".github/SECURITY.md"], ".github/SECURITY.md"),
    (["docs/SECURITY.md", "security.txt"], "security.txt"),
    (["docs/SECURITY.md", "doc/SECURITY.md"], "docs/SECURITY.md"),
    (["doc/SECURITY.md", "docs/a/SECURITY.md", "SECURITY.pdf", "docs/security-policy.md"], None),
])
def test_where_a_policy_of_the_owner_counts(paths, used):
    graph, _ = scanned(change=owner_repo(policy(*paths)))
    assert [n.attributes["path"] for n in file_nodes(graph)] == ([used] if used else [])


@pytest.mark.parametrize("entry", [{"mode": LINK}, {"size": 512_001}])
def test_policy_of_the_owner_that_was_not_opened(entry):
    graph, _ = scanned(change=owner_repo(policy("SECURITY.md", **entry)))
    assert files_of(graph) == {("security-policy", "SECURITY.md", "not-opened")}


def test_policy_in_a_listing_of_the_owner_that_was_cut():
    graph, _ = scanned(change=owner_repo(policy("SECURITY.md", truncated=True)))
    assert files_of(graph) == {("security-policy", "SECURITY.md", "found")}
    assert place(graph, "owner-security-policy")["result"] == "looked"


@pytest.mark.parametrize("change, result", [
    (None, "looked"),
    (owner_repo(POLICY, private=True), "looked"),
    (owner_repo(POLICY, name="other/.github"), "looked"),  # moved away, so GitHub no longer uses it
    (owner_repo(GitHubError("empty", status=409)), "looked"),
    (owner_repo(refused("SAML enforcement")), "not-allowed"),
    (owner_repo(refused(BY_INTEGRATION)), "not-allowed"),
    (owner_repo({"truncated": True, "tree": []}), "not-allowed"),
])
def test_no_policy_of_the_owner(change, result):
    graph, _ = scanned(change=change)
    assert files_of(graph) == set()
    assert place(graph, "owner-security-policy")["result"] == result
    assert "missing_permission" not in place(graph, "owner-security-policy")
    assert graph.node("lookup_owner-security-policy").source["url"] == "https://github.com/o"


def test_other_errors_of_the_owners_repository_stop_the_report():
    with pytest.raises(AdapterError, match="answered 502"):
        scanned(change=owner_repo(GitHubError("answered 502", status=502)))


TEMPLATE = "# Reporting a Vulnerability\nUse this section to tell people how to report a vulnerability."


@pytest.mark.parametrize("files, options, state", [
    ({"SECURITY.md": "Mail us."}, {}, "found"),
    ({"SECURITY.md": ""}, {}, "empty"),
    ({".github/security.md": TEMPLATE}, {}, "template"),
    ({"docs/SECURITY": ""}, {}, "empty"),
    ({}, {"links": {"SECURITY.md": "gone.md"}}, "not-opened"),
    ({}, {"extra": [tree_entry("SECURITY.rst", size=512_001)]}, "not-opened"),
    ({"README.md": "# Security policy\nMail us."}, {}, "found"),
])
def test_the_owners_repository_is_not_asked(files, options, state):
    """GitHub uses it only for a repository without a SECURITY file of its own, whatever that file holds."""
    graph, client = scanned(files, change=owner_repo(POLICY), **options)
    assert [n.attributes["state"] for n in file_nodes(graph)] == [state]
    assert OWNER not in client.requests
    assert place(graph, "owner-security-policy") is None


@pytest.mark.parametrize("files, own", [
    ({"README.md": "# Security policy\n"}, {("security-policy", "README.md", "empty")}),
    ({"docs/security-policy.md": ""}, {("security-policy", "docs/security-policy.md", "empty")}),
    ({"lib/SECURITY.md": "Mail us."}, set()),
    ({"docs/a/SECURITY.md": "", "SECURITY.pdf": "x"}, set()),
    ({}, set()),
])
def test_the_owners_repository_is_asked_without_an_own_policy(files, own):
    graph, _ = scanned(files, change=owner_repo(POLICY))
    assert own | {("security-policy", "SECURITY.md", "found")} <= files_of(graph)
    assert place(graph, "owner-security-policy")["result"] == "looked"


def test_a_folder_named_security_is_no_policy():
    folder = tree_entry("docs/security", mode="040000", kind="tree", size=None)
    assert OWNER in scanned(extra=[folder, submodule("SECURITY")])[1].requests


def test_the_owners_repository_does_not_inherit_from_itself():
    routes = {
        path.replace("/repos/o/r", OWNER, 1): answer
        for path, answer in range_routes([commit("a")]).items()
        if path != OWNER
    }
    routes[OWNER] = {"full_name": "o/.github", "default_branch": "main"}
    client = FakeClient(routes)
    graph = GitHubReleaseAdapter().scan(client, GitHubReleaseSource("o/.github", extended=True))
    assert place(graph, "owner-security-policy") is None
    assert client.requests.count(OWNER) == 1


@pytest.mark.parametrize("route", [TREE, f"object:{sha('README.md')}", "/repos/o/r/releases/1/assets"])
def test_a_refused_read_of_files_stops_the_report(route, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(AdapterError, match="contents: read"):
        scanned({"README.md": "x"}, change=lambda routes: routes.update({route: refused(BY_INTEGRATION)}))


def test_a_text_that_github_does_not_find_stops_the_report():
    with pytest.raises(AdapterError, match="could not find a file it listed"):
        scanned({"README.md": "x"}, change=lambda routes: routes.update({f"object:{sha('README.md')}": None}))


def test_no_email_address_from_files():
    text = "# Threat model by jo@example.org\nhttps://jo@example.org/x"
    graph, _ = scanned(
        {"docs/jo@example.org-threat-model.md": text, "docs/b.md": text, "CODEOWNERS": "* jo@example.org"},
        release_files=["jo@example.org.sig"],
        change=owner_repo(POLICY),
    )
    assert len(file_nodes(graph)) == 5
    written = json.dumps(graph_to_dict(graph))
    assert "jo@" not in written and "jo%40" not in written
    assert graph.node("file_threat-model_2").source["url"] == f"https://github.com/o/r/tree/{sha('new')}"


def test_release_files():
    def change(routes):
        routes["/repos/o/r/releases/1/assets"] += [
            {"id": 8, "name": "a.sig", "size": 0, "state": "uploaded", "digest": None},
            {"id": 9, "name": "b.sig", "size": 0, "state": "starter", "digest": None},
        ]

    graph, _ = scanned(release_files=["app.zip", "sbom.json"], change=change)
    assert files_of(graph) == {("sbom-file", "sbom.json", "found"), ("signature-file", "a.sig", "empty")}
    assert place(graph, "release-files") == {"place": "release-files", "result": "looked", "count": 3, "as_of": "scan"}


@pytest.mark.parametrize("value, as_of", [(True, "release"), (False, "scan"), ("true", "scan"), (None, "scan")])
def test_files_of_an_immutable_release_are_of_the_release(value, as_of):
    def immutable(routes):
        routes["/repos/o/r/releases/latest"]["immutable"] = value

    graph, _ = scanned(release_files=["SHA256SUMS"], change=immutable)
    assert place(graph, "release-files")["as_of"] == as_of
    assert graph.node("file_checksum-file_1").attributes["as_of"] == as_of


def test_a_release_without_an_id_stops_the_framework_report():
    with pytest.raises(AdapterError, match="unexpected answer"):
        scanned(change=lambda routes: routes["/repos/o/r/releases/latest"].pop("id"))


def changed(*versions, brought=None, path="SECURITY.md", parents=None, more=None):
    """The commits that the threat model at `path` was last changed in, the graph and the client."""

    def change(routes):
        add_history(routes, path, *versions, parents=parents)
        if brought:
            add_pull(routes, 70, [brought], reviews=[review(1)])
        if more:
            more(routes)

    graph, client = scanned({path: versions[0][1]}, change=change)
    return changed_in(graph), graph, client


def targets(graph, edge_type):
    return [e.target_id for e in graph.edges if e.type == edge_type]


def changed_in(graph):
    return targets(graph, "TEXT_LAST_CHANGED_IN")


def commit_ids(*names):
    return [f"commit_{sha(name)}" for name in names]


def looked_at(graph):
    """What the first threat model says about how many of its changes were compared."""
    return graph.node("file_threat-model_1").attributes.get("changes_looked_at")


def model(text, team="a"):
    return f"# Threat model\n{text}\n# Team\n{team}\n"


CUT = {"text": model("x"), "isTruncated": True}
BINARY = {"text": None, "isTruncated": False}


def test_an_edit_of_another_section_is_not_a_change():
    found, graph, _ = changed(("c3", model("new", "b")), ("c2", model("new")), ("c1", model("old")), brought="c2")
    assert found == commit_ids("c2")
    assert graph.node("pull_70").attributes["number"] == 70
    assert commit_ids("c2")[0] not in targets(graph, "INCLUDES")
    assert looked_at(graph) is None
    linked = {(e.source_id, e.type, e.target_id) for e in graph.edges if "70" in e.source_id + e.target_id[:7]}
    assert linked == {(*commit_ids("c2"), "MERGED_THROUGH", "pull_70"), ("pull_70", "REVIEWED_BY", "review_1")}


def test_the_commit_that_added_the_file():
    assert changed(("c1", model("x")), brought="c1")[0] == commit_ids("c1")


def file_status(name, status, path="SECURITY.md"):
    """What GitHub says that a commit did to a file, among others."""
    files = [{"filename": "other.md", "status": "added"}, {"filename": path, "status": status}]
    return {f"/repos/o/r/commits/{sha(name)}": {**commit(name), "files": files}}


@pytest.mark.parametrize("status, found", [
    ("added", ["c1"]), ("renamed", []), ("copied", []), ("modified", [])])
def test_a_commit_whose_parent_lacks_the_file(status, found):
    """A file that was moved may have had its text long before."""
    versions = [("c2", model("x", "b")), ("c1", model("x"))]
    answers = file_status("c1", status)
    named, graph, client = changed(*versions, parents={"c1": ("c0", None)}, more=lambda r: r.update(answers))
    assert (named, looked_at(graph)) == (commit_ids(*found), None)
    assert client.requests.count(*answers) == 1


def test_a_file_that_github_does_not_list_for_the_commit():
    answers = file_status("c1", "added", path="docs/SECURITY.md")
    found, graph, _ = changed(("c1", model("x")), parents={"c1": ("c0", None)}, more=lambda r: r.update(answers))
    assert (found, looked_at(graph)) == ([], None)


def test_what_a_commit_did_to_the_file_is_asked_only_if_no_parent_has_it():
    _, _, client = changed(("c2", model("x")), ("c1", model("old")))
    assert not any(route == f"/repos/o/r/commits/{sha(name)}" for route in client.requests for name in ("c1", "c2"))


def test_a_path_that_was_a_folder_before():
    """GitHub answers with an empty object for something that is no file."""
    answers = file_status("c1", "added")
    found, _, _ = changed(("c1", model("x")), parents={"c1": ("c0", {})}, more=lambda r: r.update(answers))
    assert found == commit_ids("c1")


def test_the_commit_that_added_the_section():
    assert changed(("c3", model("x", "b")), ("c2", model("x")), ("c1", "# Team\na\n"))[0] == commit_ids("c2")


def test_no_change_among_the_last_30():
    versions = [(f"c{n}", model("x", str(n))) for n in range(30)]
    found, graph, _ = changed(*versions, parents={"c29": ("c30", model("x"))})
    assert found == []
    assert looked_at(graph) == 30


def test_no_listed_commit():
    """0 would mean that evgraph did not look."""
    graph, _ = scanned({"SECURITY.md": model("x")})
    assert (changed_in(graph), looked_at(graph)) == ([], None)


def test_the_30th_change_is_looked_at():
    versions = [(f"c{n}", model("x", str(n))) for n in range(30)]
    assert changed(*versions, parents={"c29": ("c30", model("old"))})[0] == commit_ids("c29")


def test_fewer_changes_and_none_in_the_section():
    found, graph, _ = changed(("c2", model("x", "b")), ("c1", model("x")), parents={"c1": ("c0", model("x", "z"))})
    assert (found, looked_at(graph)) == ([], None)


def test_each_commit_is_compared_with_its_first_parent():
    """c3 and c2 are on parallel branches: by date they are neighbours, but both changed another section only."""
    parents = {"c3": ("c1", model("new")), "c2": ("other", model("branch")), "c1": ("base", model("old"))}
    versions = [("c3", model("new", "b")), ("c2", model("branch", "b")), ("c1", model("new"))]
    assert changed(*versions, parents=parents)[0] == commit_ids("c1")


def merge(name, *parents, path="SECURITY.md"):
    """A change to routes that gives a listed commit these parents, as (name, text)."""

    def change(routes):
        listed = next(c for c in routes[f"/repos/o/r/commits?path={path}"] if c["sha"] == sha(name))
        listed["parents"] = [{"sha": sha(parent)} for parent, _ in parents]
        for parent, text in parents:
            answer = text if text is None or isinstance(text, dict) else {"text": text, "isTruncated": False}
            routes[f"object:{sha(parent)}:{path}"] = answer

    return change


def test_a_branch_that_was_brought_up_to_date_did_not_change_the_model():
    """Its merge of main holds the text of a direct push, which its own first parent lacks."""
    update = merge("update", ("feature", model("old", "b")), ("direct", model("new")))

    def more(routes):
        update(routes)
        add_pull(routes, 70, ["update", "feature"], reviews=[review(1)])

    versions = [("update", model("new", "b")), ("direct", model("new")), ("feature", model("old", "b"))]
    found, graph, _ = changed(*versions, parents={"direct": ("base", model("old"))}, more=more)
    assert found == commit_ids("direct")
    assert targets(graph, "MERGED_THROUGH") == []


def test_the_merge_of_a_pull_request_did_not_change_the_model():
    """Its text is that of the branch, so the commit of the branch is named."""
    more = merge("merge", ("team", model("old", "b")), ("feature", model("new")))
    versions = [("merge", model("new", "b")), ("team", model("old", "b")), ("feature", model("new"))]
    parents = {"team": ("base", model("old")), "feature": ("base", model("old"))}
    assert changed(*versions, parents=parents, more=more)[0] == commit_ids("feature")


def merged_as(merge_commit, *versions, base=None, name="c2"):
    """The graph for a threat model whose newest change came through #70, merged like this onto `base`."""

    def more(routes):
        add_pull(routes, 70, [name], reviews=[review(1)])
        routes["pullRequest:70"]["mergeCommit"] = merge_commit
        routes[f"object:{sha('main')}:SECURITY.md"] = base

    return changed(*versions, more=more)[:2]


def text(content):
    return {"text": content, "isTruncated": False}


ALTERED = [("c2", model("new")), ("c1", model("old"))]
UNDONE = [("c2", model("new")), ("c1", model("tried")), ("direct", model("new")), ("c0", model("old"))]


@pytest.mark.parametrize("versions, merge_commit, base", [
    (UNDONE, merge_commit("merge", "main", "c2"), text(model("new"))),  # altered and undone in the pull request
    (ALTERED, merge_commit("merge", "main", "c2"), text(model("new", "b"))),  # a commit that main had already
    (ALTERED, merge_commit("merge", "main", "c2", "other"), text(model("new"))),
    (ALTERED, merge_commit("merge", "main", "c2"), CUT),
    (ALTERED, None, None),
])
def test_a_pull_request_that_left_the_model_as_it_was_is_not_named(versions, merge_commit, base):
    """Git leaves such a merge out of the commits of the file."""
    found, graph = merged_as(merge_commit, *versions, base=base)
    assert (found, looked_at(graph)) == ([], None)
    assert not {"PullRequest", "Review"} & {n.type for n in graph.nodes}


def test_a_pull_request_that_brought_the_text_is_named():
    found, graph = merged_as(merge_commit("merge", "main", "c2"), *ALTERED, base=text(model("old")))
    assert found == commit_ids("c2")
    assert targets(graph, "MERGED_THROUGH") == ["pull_70"]


def landed(versions, names, *, before, after=None, parents=None, brought=None, files=None, more_routes=None):
    """The commit named for a model, with #70 landed as these commits on a branch that held `before`.

    `after` is the text at the last of them, if not the released one.
    """

    def more(routes):
        add_pull(routes, 70, brought or names, reviews=[review(1)])
        routes.setdefault(f"object:{sha(names[-1])}", {})
        land(routes, 70, *names, onto="main")
        routes[f"object:{sha('main')}:SECURITY.md"] = before
        if after is not None or names[-1] not in dict(versions):
            routes[f"object:{sha(names[-1])}:SECURITY.md"] = after or text(versions[0][1])
        if more_routes is not None:
            more_routes(routes)
        if files is not None:
            routes[f"/repos/o/r/compare/{sha('main')}...{sha(names[-1])}"] = {"files": files}

    found, graph, _ = changed(*versions, parents=parents, more=more)
    assert looked_at(graph) is None
    assert targets(graph, "MERGED_THROUGH") == (["pull_70"] if found else [])
    return found


ONTO = {"c1": ("main", model("old"))}


def test_a_squash_that_brought_the_text_is_named():
    assert landed([("c1", model("new"))], ["c1"], parents=ONTO, before=text(model("old"))) == commit_ids("c1")


def test_a_rebase_that_brought_the_text_is_named():
    """GitHub names only the last commit as the merge commit. The text before the first one decides."""
    versions = [("c1", model("new"))]
    for names in (["c1", "later"], ["first", "c1"], ["first", "c1", "later"]):
        assert landed(versions, names, parents=ONTO, before=text(model("old"))) == commit_ids("c1")


def test_a_rebase_that_altered_the_text_and_undid_it_is_not_named():
    versions = [("c2", model("new")), ("c1", model("tried"))]
    for names in (["c1", "c2"], ["c1", "c2", "later"]):
        assert landed(versions, names, parents={"c1": ("main", model("new"))}, before=text(model("new"))) == []


def test_a_pull_request_on_top_of_a_squashed_one():
    """The commits of the squashed one come in with the next, but it left the text as it was."""
    versions = [("c2", model("new", "b")), ("c1", model("tried"))]
    found = landed(
        versions, ["squash"], parents={"c1": ("main", model("new"))}, before=text(model("new")), brought=["c1", "c2"]
    )
    assert found == []


@pytest.mark.parametrize("after", [text(model("old")), CUT, None])
@pytest.mark.parametrize("names", [["squash"], ["r1", "r2", "r3"]])
def test_a_text_that_was_withdrawn_before_the_merge(names, after):
    """Another pull request, built before the withdrawal, brought the text of #70 into the release."""

    def withdrawn(routes):
        routes[f"object:{sha(names[-1])}:SECURITY.md"] = after

    versions = [("c1", model("new"))]
    before = text(model("old"))
    assert landed(versions, names, parents=ONTO, before=before, brought=["c1", *names]) == commit_ids("c1")
    assert landed(versions, names, parents=ONTO, before=before, brought=["c1", *names], more_routes=withdrawn) == []


def test_a_landed_branch_that_holds_a_merge():
    """Pushed as it was, it can hold a commit that main had already. Its first commit does not say what main had."""

    def with_merge(routes):
        update = routes[f"object:{sha('last')}"]["history"]["nodes"][1]
        assert update["oid"] == sha("update")
        update["parents"]["totalCount"] = 2

    names = ["c1", "update", "last"]
    options = {"parents": ONTO, "before": text(model("old"))}
    assert landed([("c1", model("new"))], names, **options) == commit_ids("c1")
    assert landed([("c1", model("new"))], names, **options, more_routes=with_merge) == []


def test_a_landed_branch_that_ends_with_a_merge():
    """The first parent of a merge that GitHub made is no commit of the pull request."""
    commit_of_pull = merge_commit("merge", "main", "c2", first_through=70)
    found, graph = merged_as(commit_of_pull, *ALTERED, base=text(model("old")))
    assert (found, looked_at(graph)) == ([], None)


def test_more_landed_commits_than_the_pull_request_has():
    """One of them was on the branch before, for example by a direct push."""

    def fewer(routes):
        routes["pullRequest:70"]["commits"] = page([pull_commit("c2")])

    versions = [("c1", model("new"))]
    options = {"parents": ONTO, "before": text(model("old"))}
    assert landed(versions, ["c1", "c2"], **options, more_routes=fewer) == []


@pytest.mark.parametrize("answer, found", [
    ({"status": "ahead"}, ["c2"]), ({"status": "identical"}, ["c2"]),
    ({"status": "diverged"}, []), ({"status": "behind"}, []), (not_found(), [])])
def test_a_pull_request_merged_into_another_branch(answer, found):
    """Its commit came into the release another way."""

    def more(routes):
        add_pull(routes, 70, ["c2"], reviews=[review(1)])
        routes[f"/repos/o/r/compare/{sha('merge')}...{sha('new')}"] = answer

    named, graph, _ = changed(*ALTERED, more=more)
    assert (named, looked_at(graph)) == (commit_ids(*found), None)


def test_a_rebase_of_more_commits_than_are_read():
    names = ["c1", *(f"n{number}" for number in range(50))]

    def more(routes):
        add_pull(routes, 70, names)
        land(routes, 70, *names, onto="main")
        history = routes[f"object:{sha(names[-1])}"]["history"]
        history["nodes"] = history["nodes"][:50]

    found, graph, _ = changed(("c1", model("new")), parents=ONTO, more=more)
    assert (found, looked_at(graph)) == ([], None)


ADDED = {"filename": "SECURITY.md", "status": "added"}
MOVED = {"filename": "SECURITY.md", "status": "renamed"}
REMOVED = {"filename": "a.md", "status": "removed"}


@pytest.mark.parametrize("files, found", [
    ([REMOVED, ADDED], ["c1"]), ([MOVED], []), ([REMOVED], []), ([], [])])
def test_a_pull_request_that_brought_a_file_the_branch_did_not_have(files, found):
    """A file that was copied in one commit and removed in the next was moved."""

    def merged(routes):
        routes.update(file_status("c1", "added"))
        add_pull(routes, 70, ["c1", "c2"], reviews=[review(1)])
        routes["pullRequest:70"]["mergeCommit"] = merge_commit("merge", "main", "c2")
        routes[f"object:{sha('main')}:SECURITY.md"] = None
        routes[f"/repos/o/r/compare/{sha('main')}...{sha('merge')}"] = {"files": files}

    assert changed(("c1", model("x")), parents={"c1": ("c0", None)}, more=merged)[0] == commit_ids(*found)
    assert landed([("c1", model("x"))], ["c1", "c2"], before=None, files=files) == commit_ids(*found)


def test_a_pull_request_of_the_release_that_left_the_model_as_it_was():
    """The release still has it, but not as the last change to the threat model."""
    versions = [("a", model("new")), ("c1", model("old"))]
    found, graph = merged_as(merge_commit("merge", "main", "a"), *versions, base=text(model("new")), name="a")
    assert (found, looked_at(graph)) == ([], None)
    assert targets(graph, "MERGED_THROUGH") == ["pull_70"]


def test_one_of_two_models_was_brought_by_the_pull_request():
    def change(routes):
        two_models(routes)
        routes["pullRequest:70"]["mergeCommit"] = merge_commit("merge", "main", "c2")
        routes[f"object:{sha('main')}:docs/a.md"] = text(model("new"))
        routes[f"object:{sha('main')}:docs/b.md"] = text(model("old"))

    graph, _ = scanned({"docs/a.md": model("new"), "docs/b.md": model("new")}, change=change)
    linked = [(e.source_id, e.target_id) for e in graph.edges if e.type == "TEXT_LAST_CHANGED_IN"]
    assert linked == [("file_threat-model_2", *commit_ids("c2"))]
    assert targets(graph, "MERGED_THROUGH") == ["pull_70"]


def test_a_merge_that_differs_from_every_parent():
    more = merge("merge", ("a1", model("one")), ("a2", model("two")))
    assert changed(("merge", model("both")), ("a1", model("one")), more=more)[0] == commit_ids("merge")


def test_a_merge_with_a_parent_that_lacks_the_file():
    more = merge("merge", ("a1", None), ("a2", model("two")))
    assert changed(("merge", model("both")), ("a2", model("two")), more=more)[0] == commit_ids("merge")


@pytest.mark.parametrize("parents, found", [
    ([("a1", CUT), ("a2", model("x"))], ["a2"]),  # equal to one parent, whatever the other holds
    ([("a1", model("old")), ("a2", CUT)], []),
])
def test_a_merge_with_a_parent_whose_text_was_cut(parents, found):
    versions = [("merge", model("x", "b")), ("a2", model("x")), ("a0", model("old"))]
    named, graph, _ = changed(*versions, more=merge("merge", *parents))
    assert (named, looked_at(graph)) == (commit_ids(*found), None)


def test_a_change_to_another_text_than_the_released_one_is_not_named():
    """A reviewed change on another branch, which the merge did not take, is dated after the real one."""
    parents = {
        "reviewed": ("base", model("old")),
        "merge": ("direct", model("released")),
        "direct": ("base", model("old")),
    }
    versions = [("merge", model("released", "b")), ("reviewed", model("other")), ("direct", model("released"))]
    for listed in (versions, [versions[1], versions[0], versions[2]]):
        def change(routes, listed=listed):
            add_history(routes, "SECURITY.md", *listed, parents=parents)
            add_pull(routes, 70, ["reviewed"], reviews=[review(1)])

        graph, _ = scanned({"SECURITY.md": model("released", "b")}, change=change)
        assert (changed_in(graph), looked_at(graph)) == ([], None)
        assert targets(graph, "MERGED_THROUGH") == []


@pytest.mark.parametrize("answer", [CUT, BINARY])
def test_a_text_that_did_not_come_whole_makes_the_change_unknown(answer):
    versions = [("c3", model("x", "b")), ("c2", model("x")), ("c1", answer), ("c0", model("old"))]
    for at in (0, 1):  # the first change that is compared, or a later one
        found, graph, _ = changed(*versions[at:])
        assert (found, looked_at(graph)) == ([], None)
    assert "MERGED_THROUGH" not in {e.type for e in graph.edges}


@pytest.mark.parametrize("newer, older", [
    ("# Threat model\r\na  \r\n\r\n# Team\r\n", "# Threat model\na\n# Team\n"),
    ("# Team\n## Threat model\na\n", "# Threat model\na\n"),  # another level
    ("# Threat model (new)\na\n", "# Threat model\na\n"),
    ("# Threat model\na\n", "# Threat model\n# Threat model\na\n"),  # an empty one adds nothing
    ("# Threat model\na\n\n# Threat model B\nb\n", "# Threat model\na\n# Threat model B\nb\n"),
])
def test_what_is_no_change_of_a_section(newer, older):
    assert changed(("c2", newer), ("c1", older))[0] == commit_ids("c1")


def test_every_section_about_the_threat_model_counts():
    def two(second):
        return f"# Threat model\na\n# Team\nt\n# Threat model for plugins\n{second}\n"

    assert changed(("c3", two("new")), ("c2", two("old")), ("c1", model("a")))[0] == commit_ids("c3")


def test_a_section_that_moved_below_another_heading_level_and_changed():
    versions = [("c3", "# Team\n## Threat model\nb\n"), ("c2", "# Threat model\nb\n"), ("c1", "# Threat model\na\n")]
    assert changed(*versions)[0] == commit_ids("c2")


def test_a_file_known_by_its_name_is_compared_whole():
    path = "docs/threat-model.md"
    assert changed(("c2", model("x", "b")), ("c1", model("x")), path=path)[0] == commit_ids("c2")
    assert changed(("c2", "x \r\ny\r\n\r\n"), ("c1", "x\ny"), path=path)[0] == commit_ids("c1")


def two_models(routes):
    for path in ("docs/a.md", "docs/b.md"):
        add_history(routes, path, ("c2", model("new")), ("c1", model("old")))
    add_pull(routes, 70, ["c2"], reviews=[review(1)])


def test_two_models_changed_by_one_commit():
    graph, client = scanned({"docs/a.md": model("new"), "docs/b.md": model("new")}, change=two_models)
    assert changed_in(graph) == commit_ids("c2", "c2")
    assert targets(graph, "MERGED_THROUGH") == ["pull_70"]
    assert targets(graph, "REVIEWED_BY") == ["review_1"]
    assert client.requests.count("pullRequest:70") == 2  # once for its merge commit


def test_a_fourth_threat_model_is_not_looked_at():
    paths = [f"docs/{name}.md" for name in "abcd"]

    def change(routes):
        for path in paths[:3]:
            add_history(routes, path, ("c1", model("x")))

    graph, client = scanned(dict.fromkeys(paths, model("x")), change=change)
    assert changed_in(graph) == commit_ids("c1", "c1", "c1")
    looked = [n.attributes.get("changes_looked_at") for n in file_nodes(graph)]
    assert looked == [None, None, None, 0]
    assert "/repos/o/r/commits?path=docs/d.md" not in client.requests


@pytest.mark.parametrize("has_pull", [True, False])
def test_a_commit_that_is_also_in_the_release(has_pull):
    """Its pull request was read with the release, and so was that it has none."""
    found, graph, client = changed(("a", model("x")), brought="a" if has_pull else None)
    assert found == commit_ids("a") == targets(graph, "INCLUDES")
    assert targets(graph, "MERGED_THROUGH") == (["pull_70"] if has_pull else [])
    assert client.requests.count("pullRequest:70") == 3 * has_pull  # also for its merge commit and its branch
    assert client.requests.count(f"object:{sha('a')}") == 2  # once for its signature


def test_another_commit_of_a_pull_request_of_the_release():
    _, graph, client = changed(("c1", model("x")), more=lambda routes: add_pull(routes, 7, ["a", "c1"]))
    assert targets(graph, "MERGED_THROUGH") == ["pull_7", "pull_7"]
    assert client.requests.count("pullRequest:7") == 3  # also for its merge commit and its branch


def with_earlier_copy(*versions, parents=None, change=None):
    """The release has commit "a", the previous one the same content as "b", whose history is `versions`."""
    routes = range_routes([commit("a", "same", "t")], [commit("b", "same", "t")], status="diverged")
    add_files(routes, {"SECURITY.md": model("x")})
    add_history(routes, "SECURITY.md", ("a", model("x")), start="new")
    add_history(routes, "SECURITY.md", *versions, parents=parents, start="b")
    add_pull(routes, 70, ["b"], reviews=[review(1)])
    if change:
        change(routes)
    return GitHubReleaseAdapter().scan(FakeClient(routes), GitHubReleaseSource("o/r", extended=True))


def test_a_commit_that_the_previous_release_has_under_another_id():
    """The pull request belongs to the earlier commit, so the release does not count it as its own."""
    graph = with_earlier_copy(("b", model("x")), ("c1", model("old")))
    assert changed_in(graph) == commit_ids("b")
    assert [(e.source_id, e.target_id) for e in graph.edges if e.type == "MERGED_THROUGH"] == [
        (*commit_ids("b"), "pull_70")]


@pytest.mark.parametrize("status, found", [("ahead", ["b"]), ("diverged", [])])
def test_the_pull_request_of_an_earlier_copy_is_in_the_previous_release(status, found):
    def change(routes):
        routes[f"/repos/o/r/compare/{sha('merge')}...{sha('new')}"] = {"status": "diverged"}
        routes[f"/repos/o/r/compare/{sha('merge')}...{sha('old')}"] = {"status": status}

    graph = with_earlier_copy(("b", model("x")), ("c1", model("old")), change=change)
    assert changed_in(graph) == commit_ids(*found)


def test_an_earlier_copy_that_did_not_change_the_model():
    graph = with_earlier_copy(("b", model("x", "b")), ("c1", model("x")))
    assert changed_in(graph) == commit_ids("c1")
    assert targets(graph, "MERGED_THROUGH") == []


def test_no_change_found_before_an_earlier_copy():
    """The release holds a change, so "no change among the last 30" would be false."""
    versions = [(f"c{n}", model("x", str(n))) for n in range(30)]
    graph = with_earlier_copy(*versions, parents={"c29": ("c30", model("x"))})
    assert (changed_in(graph), looked_at(graph)) == ([], None)


def test_a_pull_request_read_for_a_threat_model_is_no_change_of_the_release():
    _, graph, client = changed(("c1", model("x")), brought="c1")
    assert "Changes: 1\n" in to_text(graph, [])  # the commit "a"
    assert "CHECKED_BY" not in {e.type for e in graph.edges}
    assert not any(route.startswith(f"/repos/o/r/commits/{sha('head70')}") for route in client.requests)


def test_a_pull_request_merged_after_the_release_does_not_count():
    late = "2026-02-01T00:00:00Z"
    found, graph, _ = changed(("c1", model("x")), more=lambda routes: add_pull(routes, 70, ["c1"], merged=late))
    assert found == commit_ids("c1")
    assert targets(graph, "MERGED_THROUGH") == []


def test_a_large_pull_request_of_a_threat_model_that_cannot_be_read_completely():
    def more(routes):
        add_pull(routes, 70, ["c1"], commits=page([], total=300))
        routes[f"/repos/o/r/compare/{sha('base')}...{sha('head70')}"] = {"commits": []}

    with pytest.raises(AdapterError, match="#70 has 300 commits.*--framework none") as error:
        changed(("c1", model("x")), more=more)
    assert "--since" not in str(error.value)


def test_no_history_is_read_without_a_threat_model():
    _, client = scanned({"SECURITY.md": "Mail us.", "docs/threat-model.md": "", "lib/threat-model.md": "x"})
    assert not any(route.startswith("/repos/o/r/commits?") for route in client.requests)


def test_history_is_asked_for_by_path_with_parameters():
    asked = []

    class Client(FakeClient):
        def get(self, path, params=None):
            asked.append((path, params))
            return super().get(path, params)

    path = 'docs/a "&sha=x#b.md'

    def change(routes):
        add_history(routes, path, ("c1", model("x")))

    graph, _ = scanned({path: model("x")}, change=change, client=Client)
    assert changed_in(graph) == commit_ids("c1")
    assert ("/repos/o/r/commits", {"path": path, "sha": sha("new"), "per_page": 30}) in asked


def test_earlier_texts_are_read_in_small_queries():
    sizes = []

    class Client(FakeClient):
        def graphql(self, query, variables):
            sizes.append(query.count("object(expression:"))
            return super().graphql(query, variables)

    def read(size):
        sizes.clear()
        versions = [(f"c{n}", model("x" * size, str(n))) for n in range(30)]
        # No parent is in the list, so that there are 60 texts.
        parents = {name: (f"p{n}", text) for n, (name, text) in enumerate(versions)}
        scanned(
            {"SECURITY.md": versions[0][1]},
            change=lambda routes: add_history(routes, "SECURITY.md", *versions, parents=parents),
            client=Client,
        )
        return [size for size in sizes if size]

    assert read(1) == [50, 10]
    assert read(300_000) == [3] * 20


@pytest.mark.parametrize("route", ["/repos/o/r/commits?path=SECURITY.md", f"object:{sha('c1')}:SECURITY.md"])
def test_a_refused_read_of_the_history_stops_the_report(route, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(AdapterError, match="contents: read"):
        changed(("c1", model("x")), more=lambda routes: routes.update({route: refused(BY_INTEGRATION)}))


def test_a_missing_history_stops_the_report():
    with pytest.raises(AdapterError):
        changed(("c1", model("x")), more=lambda r: r.update({"/repos/o/r/commits?path=SECURITY.md": not_found()}))


def test_no_email_address_from_the_commit_that_changed_a_threat_model():
    def more(routes):
        routes["/repos/o/r/commits?path=SECURITY.md"][0]["commit"]["message"] = "Model by jo@example.org"

    _, graph, _ = changed(("c1", model("x")), more=more)
    assert graph.node(*commit_ids("c1")).attributes["subject"] == "Model by [email removed]"
    assert "jo@" not in json.dumps(graph_to_dict(graph))
