"""What PyPI and npm list about a package, which package a release has, and what the client may ask. No network."""

import base64
import io
import json
import urllib.error
from email.message import Message
from http.client import IncompleteRead

import pytest

from evgraph.adapters._package_sites import (
    MAX_ANSWER_BYTES,
    MAX_PACKAGE_FILES,
    PackageSiteError,
    SiteClient,
    npm,
    package_of,
    pypi,
)
from growth import read_fast
from site_fakes import (
    COMMIT,
    OTHER_COMMIT,
    SiteOpener,
    encoded_subject,
    github,
    npm_provenance,
    npm_routes,
    pypi_provenance,
    pypi_routes,
    statement,
)

SDIST, WHEEL = "x-1.0.0.tar.gz", "x-1.0.0-py3-none-any.whl"
NPM, PYPI = "https://registry.npmjs.org", "https://pypi.org"


def ask(site, routes, name="x", version="1.0.0"):
    return site(SiteClient(SiteOpener(routes)), name, version)


def seen(answer):
    return answer.result, answer.repositories, answer.other_origins


# --- the client ---


def test_only_the_two_hosts_can_be_asked():
    opener = SiteOpener({})
    for host in ("api.github.com", "pypi.org.example.com", "test.pypi.org", "pypi.org:80", "PYPI.org", "x@pypi.org", ""):
        with pytest.raises(ValueError):
            SiteClient(opener).get(host, "/x")
    for path in ("x", "@example.com/", "//example.com/x", "/x?y", "/x#y", "/x y", "/a/../b", "/./x", "/x\r\nA: b", "/é"):
        with pytest.raises(ValueError):
            SiteClient(opener).get("pypi.org", path)
    assert opener.requests == []


def test_the_client_sends_nothing_but_the_address():
    opener = SiteOpener({f"{PYPI}/x": {}})
    assert SiteClient(opener).get("pypi.org", "/x") == {}
    [request] = opener.requests
    assert request.get_method() == "GET" and request.data is None
    assert dict(request.header_items()) == {"User-agent": "evgraph", "Accept": "application/json"}


def test_the_client_takes_no_token():
    with pytest.raises(TypeError):
        SiteClient(SiteOpener({}), token="t")


@pytest.mark.parametrize("name", ["../x", "x?y", "x#y", "x/../../y", "@s/x", "x%2Fy", "x\r\ny"])
def test_a_name_cannot_change_the_address(name):
    for site, start in ((pypi, f"{PYPI}/pypi/"), (npm, f"{NPM}/")):
        opener = SiteOpener({})
        site(SiteClient(opener), name, "1.0.0")
        [url] = opener.urls
        rest = url.removeprefix(start)
        assert rest != url and rest.count("/") == (2 if site is pypi else 1)
        assert not set("?#\r\n") & set(url) and "/../" not in url


@pytest.mark.parametrize("name", ["..", "."])
def test_a_name_that_is_a_folder_is_not_asked_for(name):
    for site in (pypi, npm):
        opener = SiteOpener({})
        assert site(SiteClient(opener), name, "1.0.0").result == "unreadable"
        assert opener.requests == []


def test_a_scoped_name():
    routes = npm_routes("@s/x", npm_provenance("@s/x"))
    assert set(routes) == {f"{NPM}/@s%2Fx/1.0.0", f"{NPM}/-/npm/v1/attestations/@s%2Fx@1.0.0"}
    assert ask(npm, routes, "@s/x").repositories == ("o/r",)


@pytest.mark.parametrize("site, called", [(pypi, "PyPI"), (npm, "npm")])
@pytest.mark.parametrize("failure, says", [
    (301, "a redirect"), (302, "a redirect"), (308, "a redirect"), (304, "status 304"), (401, "status 401"),
    (403, "status 403"), (429, "status 429"), (500, "status 500"), (503, "status 503"),
    (urllib.error.URLError("no route"), "no route"), (TimeoutError("timed out"), "timed out"),
    (IncompleteRead(b"x"), "cut or malformed"),
])
def test_an_error_stops_and_names_the_site(site, called, failure, says):
    class Fails:
        calls = 0

        def open(self, request, timeout=None):
            self.calls += 1
            if isinstance(failure, int):
                headers = Message()
                headers["Location"] = "https://example.com/x"
                raise urllib.error.HTTPError(request.full_url, failure, "reason", headers, io.BytesIO(b"body"))
            raise failure

    opener = Fails()
    with pytest.raises(PackageSiteError) as error:
        site(SiteClient(opener), "x", "1.0.0")
    text = str(error.value)
    assert called in text and says in text and "--package-sites" in text
    assert "example.com" not in text and "GitHub" not in text
    assert opener.calls == 1  # no redirect is followed, and nothing is asked again


def test_the_real_opener_follows_no_redirect(real_site_opener):
    handlers = [handler for handler in real_site_opener().handlers if hasattr(handler, "redirect_request")]
    assert [handler.redirect_request(None, None, 302, "", {}, "https://example.com") for handler in handlers] == [None]


def test_a_failure_after_the_first_answer_stops_too():
    routes = pypi_routes("x", {SDIST: 503})
    with pytest.raises(PackageSiteError, match="PyPI"):
        ask(pypi, routes)
    routes = npm_routes("x", 503)
    with pytest.raises(PackageSiteError, match="npm"):
        ask(npm, routes)


def test_a_cut_answer_stops_and_one_that_is_too_large_is_not_read():
    with pytest.raises(PackageSiteError, match="only part"):
        ask(pypi, {f"{PYPI}/pypi/x/1.0.0/json": (b'{"urls": []}', {"Content-Length": "13"})})
    large = (b" " * (MAX_ANSWER_BYTES + 5), {"Content-Length": str(MAX_ANSWER_BYTES + 5)})
    opener = SiteOpener({f"{PYPI}/pypi/x/1.0.0/json": large})
    assert pypi(SiteClient(opener), "x", "1.0.0").result == "unreadable"
    assert opener.most_read == MAX_ANSWER_BYTES + 1


# --- PyPI ---


def test_pypi_lists_provenance():
    answer = ask(pypi, pypi_routes("x", {SDIST: github("o/r"), WHEEL: github("O/R")}))
    assert (answer.site, answer.name, answer.version, answer.result) == ("PyPI", "x", "1.0.0", "published")
    assert (answer.repositories, answer.other_origins, answer.commits) == (("o/r",), (), ())
    assert (answer.files, answer.asked, answer.with_provenance, answer.all_read) == (2, 2, 2, True)


def test_pypi_has_no_such_package_or_no_provenance():
    assert ask(pypi, {}).result == "absent"
    answer = ask(pypi, pypi_routes("x", {SDIST: None, WHEEL: None}))
    assert (answer.result, answer.files, answer.with_provenance) == ("no-provenance", 2, 0)
    assert ask(pypi, pypi_routes("x", {})).result == "no-provenance"
    assert ask(pypi, pypi_routes("x", {SDIST: {"attestation_bundles": []}})).result == "no-provenance"


def test_pypi_lists_provenance_for_some_files():
    answer = ask(pypi, pypi_routes("x", {SDIST: github("o/r"), WHEEL: None}))
    assert (answer.result, answer.with_provenance, answer.files) == ("published", 1, 2)


@pytest.mark.parametrize("publisher, origin", [
    ({"kind": "GitLab", "repository": "o/r"}, "a GitLab repository"),
    ({"kind": "Google", "email": "jo@example.com"}, "a Google account"),
    ({"kind": "ActiveState"}, "a publisher of the kind ActiveState"),
])
def test_another_publisher_is_another_origin(publisher, origin):
    answer = ask(pypi, pypi_routes("x", {SDIST: publisher}))
    assert seen(answer) == ("published", (), (origin,))
    assert "example.com" not in repr(answer)


@pytest.mark.parametrize("publisher", [
    {}, "GitHub", {"kind": None}, {"kind": "jo@example.com"}, {"kind": "a" * 99}, {"kind": "GitHub"},
    {"kind": "GitHub", "repository": "o"}, {"kind": "GitHub", "repository": "o/r/x"},
    {"kind": "GitHub", "repository": "jo@example.com/r"}, {"kind": "GitHub", "repository": ["o/r"]},
])
def test_a_publisher_with_an_unknown_form(publisher):
    assert seen(ask(pypi, pypi_routes("x", {SDIST: publisher}))) == ("unreadable", (), ())


def test_provenance_of_another_file_is_unreadable():
    def of(**changed):
        return ask(pypi, pypi_routes("x", {SDIST: pypi_provenance(SDIST, github("o/r"), **changed)})).result

    assert of() == "published"
    assert of(digest="b" * 64) == "unreadable"
    assert of(name="y-1.0.0.tar.gz", digest=None) == "unreadable"
    assert of(digest=None) == "published"
    # The digest tells which file it is. PyPI accepts another spelling of the name.
    assert of(name="X-1.0.0.tar.gz") == "published"


@pytest.mark.parametrize("answer", [
    b"<html>", b"\xff", b"[" * 100_000, b"null", [], {}, "", 0.5, {"attestation_bundles": None},
    {"attestation_bundles": {}}, {"attestation_bundles": ""}, {"attestation_bundles": [{}]},
    {"attestation_bundles": [{"publisher": github("o/r"), "attestations": {}}]},
    {"attestation_bundles": [{"publisher": github("o/r"), "attestations": []}]},
    {"attestation_bundles": [{"publisher": github("o/r"), "attestations": [{"envelope": {"statement": "%"}}]}]},
])
def test_an_unknown_form_of_pypi(answer):
    assert ask(pypi, pypi_routes("x", {SDIST: answer})).result == "unreadable"
    assert ask(pypi, {f"{PYPI}/pypi/x/1.0.0/json": answer}).result == "unreadable"


@pytest.mark.parametrize("urls", [{}, "", None, "x", {"a": 1}, 0, [""], [{}], [{"filename": ""}], [{"filename": None}]])
def test_a_list_of_files_with_an_unknown_form(urls):
    routes = pypi_routes("x", {})
    routes[f"{PYPI}/pypi/x/1.0.0/json"]["urls"] = urls
    assert ask(pypi, routes).result == "unreadable"


@pytest.mark.parametrize("version, result", [
    ("1.0.0", "published"), ("1.0", "published"), ("v1.0.0", "published"), ("1.0.1", "unreadable"),
    ("1.0.0rc1", "unreadable"), ("", "unreadable"), (None, "unreadable"), (1, "unreadable"),
])
def test_pypi_must_answer_about_the_version(version, result):
    routes = pypi_routes("x", {SDIST: github("o/r")})
    routes[f"{PYPI}/pypi/x/1.0.0/json"]["info"]["version"] = version
    assert ask(pypi, routes).result == result


@pytest.mark.parametrize("subject", [{}, "", None, [], [{}], [None], [{"name": SDIST, "digest": ""}],
                                     [{"name": SDIST, "digest": None}], [{"name": SDIST, "digest": {"sha256": None}}]])
def test_a_subject_with_an_unknown_form(subject):
    listed = encoded_subject(subject)
    assert ask(pypi, pypi_routes("x", {SDIST: listed})).result == "unreadable"
    of_npm = statement("https://slsa.dev/provenance/v1", subject, {})
    assert ask(npm, npm_routes("x", of_npm)).result == "unreadable"


@pytest.mark.parametrize("parts", ["", {}, 0, [""]])
def test_a_list_of_sources_with_an_unknown_form(parts):
    assert ask(npm, npm_routes("x", npm_provenance(parts=parts))).result == "unreadable"


def test_a_file_that_is_not_readable_hides_no_other_origin():
    answer = ask(pypi, pypi_routes("x", {SDIST: github("a/b"), WHEEL: b"?"}))
    assert seen(answer) == ("published", ("a/b",), ())
    assert (answer.with_provenance, answer.all_read) == (1, False)
    assert ask(pypi, pypi_routes("x", {SDIST: None, WHEEL: b"?"})).result == "unreadable"


def test_only_the_first_files_are_asked_for():
    names = [f"x-1.0.0-{n}.whl" for n in range(MAX_PACKAGE_FILES + 5)]
    opener = SiteOpener(pypi_routes("x", {name: github("o/r") for name in names}))
    answer = pypi(SiteClient(opener), "x", "1.0.0")
    assert (answer.files, answer.asked, answer.with_provenance) == (25, 20, 20)
    assert len(opener.requests) == 21


# --- npm ---


@pytest.mark.parametrize("form", ["v1", "v0.2"])
def test_npm_lists_provenance(form):
    answer = ask(npm, npm_routes("x", npm_provenance(form=form)))
    assert (answer.site, answer.result, answer.repositories, answer.commits) == ("npm", "published", ("o/r",), (COMMIT,))
    assert ask(npm, npm_routes("x", npm_provenance(form=form, commit=None))).commits == ()
    other = ask(npm, npm_routes("x", npm_provenance(form=form, commit=OTHER_COMMIT)))
    assert other.commits == (OTHER_COMMIT,)


def test_npm_has_no_such_package_or_no_provenance():
    assert ask(npm, {}).result == "absent"
    assert ask(npm, npm_routes("x", None)).result == "no-provenance"
    assert ask(npm, npm_routes("x")).result == "no-provenance"  # only npm's own attestation of the upload


@pytest.mark.parametrize("form", ["v1", "v0.2"])
@pytest.mark.parametrize("address, expected", [
    ("https://github.com/o/r", (("o/r",), ())),
    ("git+https://github.com/o/r.git", (("o/r",), ())),
    ("git+https://github.com/o/r@refs/tags/v1/x", (("o/r",), ())),
    ("https://www.github.com/o/r", (("o/r",), ())),
    ("https://gitlab.com/o/r", ((), ("a repository on gitlab.com",))),
    ("git+https://gitlab.com/group/sub/r", ((), ("a repository on gitlab.com",))),
    ("https://github.com.example.com/o/r", ((), ("a repository on github.com.example.com",))),
])
def test_only_a_repository_on_github_counts_as_one(form, address, expected):
    assert seen(ask(npm, npm_routes("x", npm_provenance(address=address, form=form)))) == ("published", *expected)


@pytest.mark.parametrize("address", [
    None, "", "o/r", "https://github.com/o", "https://github.com/o/r/x", "https://jo@example.com/o/r", "https://[x",
    "ssh://github.com/o/r", "https://a b/o/r", ["https://github.com/o/r"],
])
def test_an_address_that_evgraph_cannot_read(address):
    assert seen(ask(npm, npm_routes("x", npm_provenance(address=address)))) == ("unreadable", (), ())


def test_only_the_commit_of_the_named_repository_counts():
    parts = [
        {"uri": "git+https://github.com/a/tools@refs/heads/main", "digest": {"gitCommit": OTHER_COMMIT}},
        {"uri": "pkg:npm/y@1", "digest": {"sha512": "ab"}},
        {"uri": "git+https://github.com/O/R@refs/tags/v1", "digest": {"gitCommit": COMMIT}},
    ]
    assert ask(npm, npm_routes("x", npm_provenance(parts=parts))).commits == (COMMIT,)


@pytest.mark.parametrize("commit", ["", "abc", 0, 7, "g" * 40, False])
def test_a_commit_with_an_unknown_form(commit):
    assert ask(npm, npm_routes("x", npm_provenance(commit=commit))).result == "unreadable"


def test_provenance_of_another_package_is_unreadable():
    for changed in ({"subject": "pkg:npm/y@1.0.0"}, {"subject": "pkg:npm/x@1.0.1"}, {"digest": "ab" * 64}):
        assert ask(npm, npm_routes("x", npm_provenance(**changed))).result == "unreadable", changed
    assert ask(npm, npm_routes("x", npm_provenance(digest=None))).result == "published"
    routes = npm_routes("x", npm_provenance())
    routes[f"{NPM}/x/1.0.0"]["version"] = "1.0.1"
    assert ask(npm, routes).result == "unreadable"


@pytest.mark.parametrize("answer", [
    b"<html>", b"null", [], {}, "", {"attestations": None}, {"attestations": {}}, {"attestations": ""},
    {"attestations": [{}]}, {"attestations": [{"predicateType": ""}]}, {"attestations": [{"predicateType": None}]},
    {"attestations": [{"predicateType": "https://slsa.dev/provenance"}]},
    {"attestations": [{"predicateType": "https://SLSA.dev/Provenance/v1"}]},
    {"attestations": [{"predicateType": "https://slsa.dev/provenance/v1", "bundle": {}}]},
    {"attestations": [statement("https://slsa.dev/provenance/v9", [], {})]},
])
def test_an_unknown_form_of_npm(answer):
    assert ask(npm, npm_routes("x", answer)).result == "unreadable"
    assert ask(npm, {f"{NPM}/x/1.0.0": answer}).result == "unreadable"


def test_a_package_without_a_sha512():
    """npm has only another digest for some old packages, and then there is nothing to compare."""
    for dist in ({}, {"integrity": "sha1-abc="}):
        routes = npm_routes("x", npm_provenance())
        routes[f"{NPM}/x/1.0.0"]["dist"] = dist
        assert ask(npm, routes).result == "published"


def test_the_type_inside_the_statement_counts():
    entry = npm_provenance()
    entry["predicateType"] = "https://slsa.dev/provenance/v0.2"
    assert ask(npm, npm_routes("x", entry)).result == "unreadable"


def test_a_statement_of_another_type_than_npm_lists_is_unreadable():
    """Also if all else in it has the form of the type that npm lists."""
    entry = npm_provenance()
    envelope = entry["bundle"]["dsseEnvelope"]
    signed = json.loads(base64.b64decode(envelope["payload"]))
    signed["predicateType"] = "https://example.org/other"
    envelope["payload"] = base64.b64encode(json.dumps(signed).encode()).decode()
    assert ask(npm, npm_routes("x", entry)).result == "unreadable"


def test_two_commits_of_the_named_repository_are_unreadable():
    for commits in ((COMMIT, OTHER_COMMIT), (OTHER_COMMIT, COMMIT)):
        parts = [{"uri": "git+https://github.com/o/r", "digest": {"gitCommit": commit}} for commit in commits]
        assert seen(ask(npm, npm_routes("x", npm_provenance(parts=parts)))) == ("unreadable", (), ())


def test_provenance_that_is_not_readable_hides_no_other_origin():
    answer = ask(npm, npm_routes("x", npm_provenance(address="https://github.com/a/b"), npm_provenance(address="?")))
    assert (seen(answer), answer.all_read) == (("published", ("a/b",), ()), False)


# --- which package ---


def test_names_and_versions():
    assert package_of("package.json", '{"name":"@s/x","version":"1.2.3"}', "v1.2.3") == ("@s/x", "1.2.3")
    assert package_of("package.json", '{"name":"x","version":"0.0.0"}', "v1.2.3") is None
    assert package_of("pyproject.toml", '[project]\nname = "x"\ndynamic=["version"]\n', "v1.2.3") == ("x", "1.2.3")
    assert package_of("pyproject.toml", '[tool.x]\nname = "x"\n', "v1.2.3") is None


@pytest.mark.parametrize("text, tag, expected", [
    ('{"name":"x","version":"1.2.3","private":true}', "v1.2.3", None),
    ('{"name":"x","version":"1.2.3","private":false}', "x@1.2.3", ("x", "1.2.3")),
    ('\ufeff{"name":"x","version":"1.2.3-rc.1"}', "v1.2.3-rc.1", ("x", "1.2.3-rc.1")),
    ('{"name":"x","version":"1.2.3-0"}', "v1.2.3-0", ("x", "1.2.3-0")),
    ('{"name":"x","version":"1.2.3","private":"true"}', "v1.2.3", None),
    ('{"name":"x","version":"1.2.3","private":1}', "v1.2.3", None),
    ('{"name":"x","version":"1.2.3+b"}', "v1.2.3+b", ("x", "1.2.3")),  # npm leaves "+b" out
    ('{"name":"x","version":"1.2.3+b"}', "v1.2.3", ("x", "1.2.3")),
    ('{"name":"x","version":"1.2.3-rc.1"}', "v1.2.3-rc.1+b", ("x", "1.2.3-rc.1")),
    ('{"name":"x","version":"1.2.3+b"}', "v1.2.3+c", None),
    ('{"name":"x","version":"v1.2.3"}', "v1.2.3", ("x", "1.2.3")),  # npm leaves the "v" out too
    ('{"name":"x","version":"1.2.3"}', "v9.9.9-1.2.3", None),
    ('{"name":"x","version":"1.2.3"}', "v9.9.9-rc.1.2.3", None),
    ('{"name":"x","version":"1.2.3"}', "x9.9.9_1.2.3", None),
    ('{"name":"x","version":"1.2.3"}', "9.9-1.2.3", None),
    ('{"name":"x","version":"1.2.3"}', "beta-1.2.3", None),
    ('{"name":"@s/x","version":"1.2.3"}', "@s/x@1.2.3", ("@s/x", "1.2.3")),
    ('{"name":"@s/x-2","version":"1.2.3"}', "x-2-1.2.3", ("@s/x-2", "1.2.3")),
    ('{"name":"x","version":"1.2.3"}', "server-v1.2.3", ("x", "1.2.3")),
    ('{"name":"x","version":"2.3.4"}', "v1.2.3.4", None),
    ('{"name":"x","version":"2.3.4"}', "v12.3.4", None),
    ('{"name":"x"}', "v1.2.3", None),
    ('{"version":"1.2.3"}', "v1.2.3", None),
    ('{"name":"x","version":"3"}', "v3", None),
])
def test_package_json(text, tag, expected):
    assert package_of("package.json", text, tag) == expected


@pytest.mark.parametrize("tag, expected", [
    ("1.2.3", "1.2.3"), ("release-1.2.3", "1.2.3"), ("x-v1.2.3", "1.2.3"), ("X_1.2.3", "1.2.3"), ("v1.2.3rc1", "1.2.3rc1"),
    ("v1.2.3-rc.1", "1.2.3-rc.1"), ("v2026.10", "2026.10"), ("nightly", None), ("v3", None),
    ("server-v1.2.3", None),  # perhaps the version of another part of the repository
])
def test_the_version_of_a_python_package_can_come_from_the_tag(tag, expected):
    found = package_of("pyproject.toml", '[project]\nname = "x"\n', tag)
    assert found == (None if expected is None else ("x", expected))


@pytest.mark.parametrize("version, tag, same", [
    ("1.2.3", "v1.2.3", True), ("1.2.3", "server-v1.2.3", True), ("1.2.4", "v1.2.3", False), ("0.0.0", "v1.2.3", False),
    ("1.2.3rc1", "v1.2.3-rc.1", True), ("1.2.3a1", "v1.2.3-alpha.1", True), ("1.2", "v1.2.0", True),
    ("1.2.3", "v1.2.3rc1", False), ("1.2.3.post1", "v1.2.3", False), ("1.2.3.dev1", "v1.2.3", False),
    ("1", "v2.0b1", False), ("0", "v1.2.3rc0", False), ("0", "v1.2.3-rc0", False), ("2", "v1.0.0-beta-2", False),
    ("0.0", "v1.2-rc0.0", False), ("1.0", "v2.0.0-py1.0", False), ("1.0", "x2.0-1.0", False), ("2", "x1.0-2", False),
    ("1", "v1.0.0.dev1", False), ("2", "1.0.post2", False), ("1.0", "2.0_1.0", False), ("1.0", "release2.0-1.0", False),
    ("1.0", "libv2.0.0-1.0", False), ("1.0", "libV2.0-1.0", False), ("1", "foo2.0snapshot1", False),
    ("1.0", "foo2.0snapshot1.0", False), ("1.0", "app2.0-1.0", True), ("1.2.3", "apiv2-1.2.3", True),
    ("1.2.3", "py3.10v1.2.3", True), ("1.0", "rc-1.0", False), ("1.0", "py3.10rc1.0", False), ("02", "2024-01-02", False),
    ("3", "v3", True), ("1.2.3", "py3.10-v1.2.3", True), ("1.2.3", "py3.10-1.2.3", True), ("2.1", "log4j-2.1", True),
    ("1.2.3", "r1.2.3", True), ("1.2.3", "refs/x@1.2.3", True), ("2.0b1", "v2.0b1", True), ("1.0.post2", "v1.0-2", True),
    ("1.2.3+local", "v1.2.3", False), ("2026.1.2", "2026.01.02", True), ("1.2.3", "nightly", False), ("?", "v1.2.3", False),
])
def test_a_fixed_version_must_be_that_of_the_tag(version, tag, same):
    text = f'[project]\nname = "x"\nversion = "{version}"\n'
    assert package_of("pyproject.toml", text, tag) == (("x", version) if same else None)


@pytest.mark.parametrize("text", [
    "[project]\nname='x'",
    '[ "project" ] # c\r\n"name" = "x" # c\r\n',
    'project.name = "x"\n',
    '\ufeff# c\n[build-system]\nrequires = ["a", # ]\n "b]"]\n[project]\ndescription = """\n[tool]\nname = "y"\n"""\nname = "x"',
    '[project]\nname = "x"\n[project.scripts]\nname = "y:z"\n[[tool.a]]\nname = "y"\nversion = "9"\n[tool]\nproject.name = "y"',
    "[project]\nauthors = [{name = 'y', email = 'z'}]\nname = \"x\"\ndescription = '''it's ''''\n",
])
def test_forms_of_pyproject(text):
    assert package_of("pyproject.toml", text, "v1.2.3") == ("x", "1.2.3")


@pytest.mark.parametrize("text", [
    'project = {name = "x"}\n', '[[project]]\nname = "x"\n', '[project]\nname = "x"\nname = "y"\n', "[project]\nname = x\n",
    '[project]\nname = """x"""\n', '[project]\nname = "\\u0078"\n', '[project]\nname = "x\n', '[project]\nname = ["x"\n',
    '[project]\nname = "x"]\n', '[project]\nname = "../x"\n', '[project]\nname = "x"\nversion = 1\n', "[project]\n???\n",
    '[project]\ndescription = """\nname = "x"\n', '[project.name]\na = "x"\n', '[project]\nname.a = "x"\n',
    '[project]\nname = "x" "y"\n', '[project]\nname = "x"\n[tool.y\n',
])
def test_what_evgraph_cannot_read_for_certain_is_refused(text):
    with pytest.raises(ValueError):
        package_of("pyproject.toml", text, "v1.2.3")


@pytest.mark.parametrize("text", [
    "", "{", "[]", "[" * 100_000, '{"name":"../x","version":"1.2.3"}', '{"name":"jo@example.com","version":"1.2.3"}',
    '{"name":["x"],"version":"1.2.3"}', '{"name":null,"version":"1.2.3"}', '{"name":"x","version":null}',
])
def test_a_package_json_that_evgraph_cannot_read_is_refused(text):
    with pytest.raises(ValueError):
        package_of("package.json", text, "v1.2.3")


@pytest.mark.parametrize("part", [
    '"""a', "'''a", '"a', "[", "[a", "a.", "a .", "a = [", 'a = "\\', "a = '", "a = 1\n", "[a]\n", " ", "\t#", '""""', "a=''''\n",
])
def test_a_hostile_pyproject_is_read_fast(part):
    def read(size):
        for start in ("[project]\n", "[project]\nname = "):
            try:
                package_of("pyproject.toml", start + part * (size // len(part)), "v1.2.3")
            except ValueError:
                pass

    read_fast(read)


def test_no_test_reaches_a_package_site():
    """The client without a stand-in, as every scan in these tests would use it."""
    with pytest.raises(AssertionError, match="network"):
        pypi(SiteClient(), "x", "1.0.0")
