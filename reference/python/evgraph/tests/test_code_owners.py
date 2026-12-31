"""Which owners a CODEOWNERS file gives to a path."""

import sys

import pytest

from evgraph.adapters import _code_owners
from evgraph.adapters._code_owners import MAX_OWNER_LINES, owner_lines, owners_by_path, owners_of
from growth import SIZE, read_fast


@pytest.mark.parametrize("line, path, owned", [
    ("* @a", "x/y.py", True), ("*.js @a", "x/y.js", True), ("/docs/ @a", "docs/a/b", True), ("docs/* @a", "docs/a", True),
    ("docs/* @a", "docs/a/b", False), ("apps/ @a", "x/apps/y", True), ("/apps @a", "x/apps/y", False),
    ("**/logs @a", "a/logs/b", True), ("/a/**/b @a", "a/b", True), ("/scripts/** @a", "scripts/a/b", True),
    ("[ab] @a", "a", False), ("a\\ b @a", "a b", True),
    # A slash at the end means a folder, a slash before it the top folder.
    ("apps/ @a", "apps", False), ("apps/ @a", "x/apps", False), ("/apps @a", "apps", True), ("docs/a @a", "x/docs/a", False),
    ("docs/a @a", "docs/a/b/c", True), ("docs/*/ @a", "docs/a", False), ("docs/*/ @a", "docs/a/b/c", True),
    ("docs/*.md @a", "docs/x.md", True), ("docs/*.md @a", "docs/a/x.md", False), ("/* @a", "a", True), ("/* @a", "a/b", False),
    ("/*/x @a", "a/x/y", True), ("/*/x @a", "x", False), ("** @a", "a/b", True), ("**/ @a", "a", True), ("**/ @a", "a/b", True), ("/**/ @a", "a", True),
    ("/** @a", "a", True), ("/a/** @a", "a", False), ("a/**/ @a", "a/b", True), ("a/**/ @a", "a/b/c", True), ("a/**/ @a", "a", False),
    ("/a/**/b @a", "a/x/y/b/c", True), ("/a/**/b @a", "a/x/y", False), ("a?c @a", "x/abc", True), ("a?c @a", "ac", False),
    ("a*b*c @a", "a1b2b3c", True), ("a*b*c @a", "a1b2b3", False), ("a*a @a", "a", False), ("a*a @a", "aa", True), ("Docs/ @a", "docs/a", False), ("*.js @a", ".js", True),
    ("a** @a", "x/abc", True), ("**/a/** @a", "x/a/b", True), ("**/a/** @a", "x/b", False), ("**/** @a", "a", True),
    # Whether "/*" at the end holds folders depends on the part before it.
    ("**/docs/* @a", "a/docs/x", True), ("**/docs/* @a", "a/docs/x/y", False), ("a/**/* @a", "a/b/c/d", True), ("**/* @a", "a/b", True),
    # A backslash before a bracket, a space, "#" or another backslash.
    ("/app/\\[id\\]/ @a", "app/[id]/page.tsx", True), ("/app/\\[id\\]/ @a", "app/i/page.tsx", False),
    ("a\\\\b @a", "a\\b", True), ("/src/C\\#/ @a", "src/C#/x", True), ("/a\\ b/ @a", "a b/c", True),
    # What GitHub does not take for a line of the file.
    ("/ @a", "a", False), ("a***b @a", "ab", False), ("# * @a", "a", False), ("x[ab] @a", "xa", False), ("![a] @a", "b", False),
    ("* a", "a", False), ("* @a b", "a", False), ("* @a @", "a", False), ("* jo@example", "a", False), ("* jo@example.c", "a", False),
    ("* jo@example.org", "a", True), ("* @a\u00a0", "a", False), ("* @a\x0b", "a", False), ("* @a\u200b", "a", False),
    ("* @o/a.b", "a", False), ("* @o/a_b-c", "a", True), ("*\u00a0@a", "a", False), ("\f @a", "a", False),
    # A comment begins anywhere.
    ("*.js @a#web team", "x.js", True), ("/src/C#/ @a", "src/C/x", False), ("*#@a", "x", False), (" \t* \t @a\t", "x", True),
    ("* @a\r", "x", True),
])
def test_owner_patterns(line, path, owned):
    assert bool(owners_of(owner_lines(line), path)) is owned


def test_the_last_line_wins_and_can_take_owners_away():
    lines = owner_lines("* @a\n/x @b # note\n/x/y\n")
    assert [owners_of(lines, path) for path in ("z", "x/z", "x/y")] == [("@a",), ("@b",), ()]


def test_a_wrong_line_does_not_take_owners_away():
    assert owners_of(owner_lines("* @a\n/x b\n/[x]"), "x") == ("@a",)


def test_a_comment_can_take_the_owners_of_a_line_away():
    assert owners_of(owner_lines("* @a\n/src/C#/ @b"), "src/C/x") == ()


@pytest.mark.parametrize("pattern", [
    "!x", "!/x", "!x/", "\\#a", "x\\[a", "x\\]\\]\\[", "\\[id\\]", "\\@a", "a\\*", "a" * 501,
])
def test_a_line_that_evgraph_cannot_read_leaves_the_files_open(pattern):
    """GitHub may give any file to it. A later line still decides, and an earlier one does not."""
    lines = owner_lines(f"* @a\n{pattern} @b\n/docs/ @c")
    assert owners_by_path(lines, ["x", "a/b", "docs/x"]) == {"docs/x": ("@c",)}


def test_a_backslash_at_the_end_of_a_pattern():
    assert owners_by_path(owner_lines("* @a\n/a\\"), ["x"]) == {}


def test_a_sign_for_one_character_and_a_character_outside_ascii():
    lines = owner_lines("* @a\n?.txt @b\n/x/?? @c")
    paths = ["a.txt", "é.txt", "ab.txt", "éa.txt", "é/a.txt", "x/日", "x/ab", "é/b", "aé.txt"]
    found = owners_by_path(lines, paths)
    # Not "é.txt": one character, but two bytes.
    assert found == {
        "a.txt": ("@b",), "ab.txt": ("@a",), "éa.txt": ("@a",), "é/a.txt": ("@b",), "x/日": ("@a",), "x/ab": ("@c",),
        "é/b": ("@a",), "aé.txt": ("@a",),
    }
    assert owners_by_path(owner_lines("?? @a"), ["é", "éa", "日"]) == {"日": ()}


@pytest.mark.parametrize("before", range(9))
def test_a_file_that_only_one_reading_gives_an_owner_is_left_open(before):
    """At any line number: "é" has an owner if "?" is a character, and none if it is a byte."""
    lines = owner_lines("/x @b\n" * before + "? @a")
    assert owners_by_path(lines, ["é", "e"]) == {"e": ("@a",)}


def test_escaped_brackets_and_a_path_with_backslashes():
    lines = owner_lines("* @a\n/x\\[id\\]/ @b")
    found = owners_by_path(lines, ["x[id]/a", "x\\[id\\]/a", "y\\a"])
    assert found == {"x[id]/a": ("@b",), "y\\a": ("@a",)}


def test_the_kinds_of_owners():
    lines = owner_lines("\ufeff*\t@Ann  @Org/Team-x jo@Example.org #@no\r\n")
    assert owners_of(lines, "x") == ("@ann", "@org/team-x", "jo@example.org")


def test_too_many_lines():
    assert owner_lines("\n" * MAX_OWNER_LINES) == []
    assert owner_lines("\n" * MAX_OWNER_LINES + "x") is None


def test_many_globs_and_files():
    # Few enough globs that a scan of all paths for each path stands out against the time to match them.
    lines = owner_lines("".join(f"*.e{n} @x\n/src/*/*_{n}.go @y\n" for n in range(5)) + "/src/p1/ @z\n")

    def judge(files):
        paths = [f"src/part{n % 4_900}/folder{n}/file{n}.py" for n in range(files)]
        assert len(owners_by_path(lines, paths)) == files

    read_fast(judge, 40_000)


def test_the_index_finds_the_last_line_among_all_kinds():
    """Lines are found by a folder or a name in them. That must not change which one is the last."""
    patterns = ["*", "/a", "a/", "b", "*.py", "/a/b/", "/a/*/c", "**/c", "a/**/d.py", "/*/b", "docs/*", "?.py", "/a/b/c", "a/b*"]
    paths = ["a", "a/b", "a/b/c", "a/x/c/y", "b/a/d.py", "a/x/d.py", "docs/a", "docs/a/b", "x/b/c", "d.py", "a/bc/d", "q"]
    for shift in range(len(patterns)):
        turned = patterns[shift:] + patterns[:shift]
        lines = owner_lines("\n".join(f"{pattern} @u{at}" for at, pattern in enumerate(turned)))
        for path in paths:
            holding = [line.owners for line in lines if owners_of([line], path)]
            assert owners_of(lines, path) == (holding[-1] if holding else ())


@pytest.mark.parametrize("pattern, path", [
    ("a*" * 200 + "b", lambda n: "a" * n), ("**/a/**/a/**/b", lambda n: "a/" * (n // 2) + "c"),
    ("*" + "a?" * 200 + "b", lambda n: "a" * n), ("a*b", lambda n: "x/" * (n // 2)),
], ids=["names", "folders", "one-sign", "depth"])
def test_matching_time_grows_with_the_pattern(pattern, path):
    lines = owner_lines(f"{pattern} @x")
    assert lines
    read_fast(lambda size: owners_of(lines, path(size)), 4_096)  # the longest path of Linux


@pytest.mark.parametrize("piece", ["/a*b*c*d* @x\n", "\\ ", "a", "@", " @a", " #", "\\", "* a@b ", "/", "**/", "\\[", "a@b.c", "@a#", "\r", "\x0b", "a@.", "!"])
def test_reading_the_lines_takes_time_that_grows_with_them(piece):
    read_fast(lambda size: owner_lines((piece * (size // len(piece) + 1))[:size]), SIZE)


def test_thousands_of_lines_and_a_hundred_thousand_files():
    lines = owner_lines("* @a\n*.md @b\n" + "".join(f"/src/part{n}/ @u{n}\n" for n in range(4_900)))

    def judge(files):
        paths = [f"src/part{n % 4_900}/folder/file{n}.py" for n in range(files)]
        assert len(owners_by_path(lines, paths)) == files

    read_fast(judge, 100_000)


HOSTILE = [
    "z" + "*a" * 47, "*" + "a*" * 40 + "b", "?" * 100, "/s*/" + "*/" * 40 + "x*",
    # The length and the ends of these fit a name, so that all of the pattern is tried.
    "*" + "a*" * 20 + "b*.py", "*" + "a?" * 10 + "b*.py", "/**/a*/**/b*/**/*.py",
]


def lines_run(call, most):
    """How many lines of _code_owners.py the call runs. It fails as soon as there are more than `most`."""
    ran = 0

    def trace(frame, event, _):
        nonlocal ran
        if frame.f_code.co_filename != _code_owners.__file__:
            return None
        if event == "line":
            ran += 1
            assert ran <= most, "much work that no step counts"
        return trace

    before = sys.gettrace()
    sys.settrace(trace)
    try:
        call()
    finally:
        sys.settrace(before)
    return ran


@pytest.mark.parametrize("pattern", HOSTILE)
def test_the_limit_of_steps_limits_the_work(pattern, monkeypatch):
    """MAX_STEPS ends the matching only if every part of it is counted. All of it would be millions of lines here."""
    limit, for_a_step = 20_000, 15
    lines = owner_lines(f"{pattern} @x\n" * 5_000)
    paths = [f"src/{'a' * 60}/{n}{'a' * 30}.py" for n in range(10_000)]
    monkeypatch.setattr(_code_owners, "MAX_STEPS", 0)
    to_prepare = lines_run(lambda: owners_by_path(lines, paths), 1_000_000)
    monkeypatch.setattr(_code_owners, "MAX_STEPS", limit)
    lines_run(lambda: owners_by_path(lines, paths), to_prepare + for_a_step * limit)


def test_beyond_the_limit_of_work_the_rest_is_left_out(monkeypatch):
    lines = owner_lines("*b*c*d @a\n" * 100)
    paths = [f"{n}bbbbd" for n in range(100)]
    assert set(owners_by_path(lines, paths)) == set(paths)
    monkeypatch.setattr(_code_owners, "MAX_STEPS", 5_000)
    judged = owners_by_path(lines, paths)
    assert 0 < len(judged) < 100 and list(judged) == paths[:len(judged)]


def test_the_limit_holds_within_one_file(monkeypatch):
    monkeypatch.setattr(_code_owners, "MAX_STEPS", 1_000)
    assert owners_by_path(owner_lines("*a*c*b @a\n" * 5_000), ["a" * 200 + "b", "x"]) == {}
