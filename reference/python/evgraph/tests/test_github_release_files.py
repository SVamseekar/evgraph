import json
import threading

import pytest

from evgraph.adapters._github_client import GitHubError
from evgraph.adapters.github_release import GitHubReleaseAdapter, GitHubReleaseSource
from evgraph_core import AdapterError, graph_to_dict
from github_fakes import (
    BY_INTEGRATION,
    FakeClient,
    add_files,
    add_release_files,
    blob_id,
    commit,
    range_routes,
    refused,
    sha,
    tree_entry,
)

TREE = f"/repos/o/r/git/trees/{sha('new')}"
OWNER = "/repos/o/.github"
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
    ("docs/a.txt", "../gone.txt", (0, [])),
    ("COPYING", "src/model.md", (0, [])),
    ("COPYING", "/etc/x", (0, [])),
    ("source", "src", (0, [])),
    ("source.md", "src", (0, [])),
    # LICENSE was read, but not for headings.
    ("docs/license.rst", "../LICENSE", (1, [])),
    # Not documents, or not in a searched place.
    ("docs/logo.png", "../src/logo.png", (0, [])),
    ("lib/model.md", "../src/model.md", (0, [])),
])
def test_where_a_link_leads(path, target, expected):
    assert unread(scanned(REAL, links={path: target})[0]) == expected


@pytest.mark.parametrize("answer", [
    {"text": None, "isTruncated": False}, {"text": "../README.md", "isTruncated": True}])
def test_a_link_whose_target_did_not_come(answer):
    def change(routes):
        routes[f"object:{blob_id('docs/a2.md')}"] = answer

    assert unread(scanned(REAL, links={"docs/a2.md": "../README.md"}, change=change)[0]) == (1, [])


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
    names = ["SECURITY.md", "docs/threat-model.pdf", "CODEOWNERS", "go.mod", "Makefile", "uv.lock"]
    graph, _ = scanned({"README.md": "x"}, links=dict.fromkeys(names, "README.md"))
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


def owner_repo(tree, private=False, name="o/.github"):
    def change(routes):
        routes[OWNER] = {"full_name": name, "private": private}
        routes[f"{OWNER}/git/trees/HEAD"] = tree
        routes[f"object:{sha('p')}"] = {"text": "Mail us.", "isTruncated": False}

    return change


def policy(*paths, truncated=False, **entry):
    return {"truncated": truncated, "tree": [tree_entry(path, blob=sha("p"), **entry) for path in paths]}


POLICY = policy("SECURITY.md")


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


def test_the_owners_repository_is_asked_unless_a_policy_was_found():
    empty, client = scanned({"SECURITY.md": ""})
    assert OWNER in client.requests and files_of(empty) == {("security-policy", "SECURITY.md", "empty")}
    assert OWNER not in scanned({"SECURITY.md": "Mail us."})[1].requests


def test_the_owners_repository_does_not_inherit_from_itself():
    routes = {
        path.replace("/repos/o/r", OWNER, 1): answer
        for path, answer in range_routes([commit("a")]).items()
        if path != OWNER
    }
    routes[OWNER] = {"full_name": "o/.github"}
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
            {"name": "a.sig", "size": 0, "state": "uploaded"}, {"name": "b.sig", "size": 0, "state": "starter"}]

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
