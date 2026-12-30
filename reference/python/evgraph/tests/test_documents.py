import pytest
from growth import SIZE, read_fast

from evgraph.adapters._documents import (
    DOCUMENTS,
    Match,
    holds,
    is_searched,
    match_document,
    match_elsewhere,
    match_unread,
    plain,
    section_texts,
    sections,
    wants_text,
    whole_text,
)

TEMPLATE = "# Security Policy\n\n## Reporting a Vulnerability\n\nUse this section to tell people how to report a vulnerability.\n"


def states(path, text):
    return {m.kind: m.state for m in match_document(path, text, "o/r")}


@pytest.mark.parametrize("text, restructured, expected", [
    ("# A\ntext\n", False, [("A", True)]),
    ("# A\n\n# B\nx", False, [("A", False), ("B", True)]),
    ("# A\n## B\nx", False, [("A", True), ("B", True)]),
    ("# A\n## B\n", False, [("A", False), ("B", False)]),
    ("```\n# no\n```\n# A ##\nx", False, [("A", True)]),
    ("~~~~\n```\n# no\n~~~~\n# A\n", False, [("A", False)]),
    ("    # no\n#no\n", False, []),
    ("<!--\n# no\n-->\n# A\n<!-- fill in -->\n", False, [("A", False)]),
    ("Threat model\n============\nx\n\nB\n---\n", False, [("Threat model", True), ("B", False)]),
    ("- a\n---\n| a |\n---\ntext\n\n---\n", False, []),
    ("\ufeff# A\r\nx\r\n", False, [("A", True)]),
    ("Title\n=====\n\nThreat model\n------------\nx\n", True, [("Title", True), ("Threat model", True)]),
    ("=====\nTitle\n=====\n\nB\n=\n\nCode review\n===========\n", True, [("Title", True), ("Code review", False)]),
    (".. note to self\n   Threat model\n   ------------\n\nB x\n---\n", True, [("B x", False)]),
    ("---\n# Threat model\n---\n# A\nx", False, [("A", True)]),
    ("---\n# A\nx", False, [("A", True)]),
    ("::\n\n   Threat model\n   ------------\n", True, []),
])
def test_sections(text, restructured, expected):
    assert [(s.heading, s.has_text) for s in sections(text, restructured)] == expected


def test_text_of_a_section_ends_at_the_next_heading_of_its_level():
    section = sections("# P\n## Threat model\na\n### Deep\nb\n## Other\nc\n")[1]
    assert "a" in section.text and "b" in section.text and "c" not in section.text


@pytest.mark.parametrize("phrase, value, expected", [
    ("threat model", "The Node.js Threat-Models", True),
    ("threat model", "THREAT_MODEL", True),
    ("secure coding", "Insecure coding", False),
    ("security policy", "Content Security Policy (CSP)", False),
    ("security policy", "[Security Policy](x)", True),
    ("security requirements", "requirements", False),
    ("threat model", "`threat` **model**", True),
])
def test_holds(phrase, value, expected):
    assert holds(phrase, value) is expected


@pytest.mark.parametrize("path, text, expected", [
    ("SECURITY.md", "Write to us.", {"security-policy": "found"}),
    ("security", "Write to us.", {"security-policy": "found"}),
    ("SECURITY.md", "# Security\n<!-- to do -->\n", {"security-policy": "empty"}),
    ("SECURITY.md", TEMPLATE, {"security-policy": "template"}),
    ("SECURITY.md", TEMPLATE + "\n| 9.x | yes |\n", {"security-policy": "template"}),
    ("docs/help.md", TEMPLATE, {"security-policy": "template"}),
    ("SECURITY.md", "Mail us.\n# Threat model\nx", {"security-policy": "found", "threat-model": "found"}),
    ("docs/a/security.rst", "Text", {}),
    ("docs/web.md", "# Content Security Policy (CSP)\nx", {}),
    ("README.md", "We follow a threat model.", {}),
    ("docs/notes.txt", "# Threat model\nx", {}),
    ("docs/code-review.adoc", "= Code review\n// to do\n", {"code-review-rule": "empty"}),
    ("docs/adr/0001-login.md", "# Reduce the security risk of logins\nx", {"security-decision-record": "found"}),
    ("docs/adr/0002-names.md", "# Names\nsecurity", {}),
    ("decisions/1.md", "# Threat\n", {"security-decision-record": "empty"}),
    ("src/adr/1.md", "# Security\nx", {}),
    ("requirements.txt", "requests==2.0", {}),
])
def test_what_a_file_is(path, text, expected):
    assert states(path, text) == expected


def test_one_match_for_a_kind():
    text = "# Threat model\n\n# Threat model\nThe second one. https://example.org\n"
    assert match_document("docs/a.md", text, "o/r") == [
        Match("threat-model", "docs/a.md", "found", "Threat model", ("example.org",))
    ]
    assert match_document("docs/threat-model.md", text, "o/r") == [
        Match("threat-model", "docs/threat-model.md", "found", None, ("example.org",))
    ]


def test_kinds_come_in_the_order_of_the_list():
    text = "\n".join(f"# {phrases[0]}\nx" for phrases in reversed(DOCUMENTS.values()))
    assert [m.kind for m in match_document("docs/a.md", text, "o/r")] == list(DOCUMENTS)


@pytest.mark.parametrize("path, expected", [
    ("SECURITY.md", True), (".github/SECURITY.md", True), ("Docs/a/b.md", True), ("doc/x.rst", True), ("adr/1.md", True),
    (".github/skills/code-review/SKILL.md", False), ("src/README.md", False),
    ("CHANGELOG.md", False), ("docs/releasenotes/1.0.rst", False), ("doc/changelogs/V20.md", False), ("CHANGES.rst", False),
    ("docs/release-notes/1.md", False), ("HISTORY.md", False), ("NEWS", False),
])
def test_searched_places(path, expected):
    assert is_searched(path) is expected


@pytest.mark.parametrize("path, expected", [
    ("docs/a.MD", True), ("doc/a.adoc", True), ("LICENSE", True), ("docs/a.pdf", False), ("src/a.md", False),
])
def test_files_whose_text_is_wanted(path, expected):
    assert wants_text(path) is expected


def test_files_that_are_not_opened():
    assert [m.state for m in match_unread("docs/threat-model.pdf")] == ["not-opened"]
    assert [m.kind for m in match_unread("SECURITY.md")] == ["security-policy"]
    assert match_unread("docs/threat-model.png") == []
    assert match_unread("src/threat-model.pdf") == []
    assert [m.kind for m in match_elsewhere(".agents/threat-models.md")] == ["threat-model"]


@pytest.mark.parametrize("path", [
    "src/SECURITY.md", "SECURITY.md", "docs/threat-model.md", "src/changelog/threat-model.md",
    "src/adr/security.md", "scripts/fuzzing", "src/fuzzing.py",
])
def test_nothing_elsewhere(path):
    assert match_elsewhere(path) == []


def test_hosts_of_links():
    text = "[a](https://jo:pw@Example.org:8/x) https://github.com/o/r/security <https://example.org/y> mailto:jo@b.org"
    assert match_document("SECURITY.md", text, "o/r")[0].hosts == ("example.org",)


@pytest.mark.parametrize("text, expected", [
    ("[a](https://a.org)[b](HTTPS://b.org).", ("a.org", "b.org")),
    ("**https://a.org**, https://b.org.", ("a.org", "b.org")),
    ("https://github.com/o/r.git https://GitHub.com/O/R#x", ()),
    ("https://github.com/o/r2 https://other.org/o/r", ("github.com", "other.org")),
    ("http://[::1]:8/x", ("::1",)),
    ("http://[::1 http://[] http:// https://a%40b.org http://jo%40b.org@c.org", ("c.org",)),
    ("https://jo:p(w@a.org https://jo:pw/x@b.org", ("a.org",)),
    ("https://jo:" + "9" * 2000 + "@a.org", ("a.org",)),
    ("https://jo:pa'ss@a.org https://jo:#x@b.org https://jo:pa\\ss@c.org", ("a.org", "c.org")),
    ("<!-- https://a.org -->", ()),
    ("[a](https://a.org)[b](mailto:x@y.org)", ("a.org",)),
    ("[![b](https://a.org)](mailto:x@y.org) [c](https://c.org)![d](mailto:x@y.org)", ("a.org", "c.org")),
    # Without the brackets of a link on both sides it can be a user name.
    ("https://jo.smith)[x]/y@b.org https://jo.smith)/x@b.org", ()),
])
def test_hosts_hold_no_user_names_and_nothing_raises(text, expected):
    assert match_document("SECURITY.md", text, "o/r")[0].hosts == expected


HOSTILE = [
    "<!--", "[", "#", "`", "# ", "# [", "=\n", "a\n=\n", "# a\n", "[a](", "\n", "***\na\n", "---\n",
    "# threat model\n", "# security policy\nx\n", "## security\n# hardening\n",
    "# [![a](b)](c)\n", "# <a>x</a> http://\n", "a <!-- ", "` <!-- ", "` `` ``` <!-- ", "<pre>\n", "    <!--\n",
    "https://a.org)", "https://a.org,", "<!-- a --> `<!--` ",
    "](http://a)", "](http://a)[",
    "http://", "https://a.org ", "http://a@", "https://github.com/o/r ", "http://[", "https://" + "a" * 999,
]


@pytest.mark.parametrize("part", HOSTILE)
@pytest.mark.parametrize("path", ["docs/adr/SECURITY.md", "SECURITY.md", "SECURITY.rst"])
def test_hostile_text_is_read_fast(path, part):
    read_fast(lambda size: match_document(path, (part * size)[:size], "o/r"))


@pytest.mark.parametrize("start", [
    lambda size: "# threat model\nx\n",  # a section with text before many headings of the same kind
    lambda size: "# threat model\n" + "\n" * (size // 2),  # a long section without text before them
])
def test_many_headings_of_one_kind_are_read_fast(start):
    read_fast(lambda size: match_document("a.md", (start(size) + "## threat model\n" * size)[:size], "o/r"))


@pytest.mark.parametrize("restructured", [False, True])
def test_hostile_headings_are_compared_fast(restructured):
    read_fast(lambda size: [plain(s.heading) for s in sections(("# [" * size)[:size], restructured)])


def test_many_levels_are_read_fast():
    levels = "\n".join("#" * (1 + i % 6) + " a\nx" for i in range(SIZE // 7))
    read_fast(lambda size: match_document("a.md", levels[:size], "o/r"))
    # Every heading in a style of its own would nest each one inside the last.
    text = "".join(f"a\n{chr(code) * 3}\n" for code in range(0x2190, 0x2BFF))
    read_fast(lambda size: match_document("a.rst", (text * 60)[:size], "o/r"))


@pytest.mark.parametrize("text, expected", [
    ("https://jo.smith%40corp.com", ()),
    ("https://jo.smith:pw/x@b.org", ()),
    ("https://jo-smith%40c.com", ()),
    ("https://jo.smith:?x@b.org https://jo_smith:#x@b.org", ()),
    ("see https://a.org: now", ("a.org",)),
    ("https://a.org.", ("a.org",)),
    ("https://a.org:", ("a.org",)),
    ("(https://a.org), 'https://b.org' https://c.org| https://d.org)and", ("a.org", "b.org", "c.org", "d.org")),
])
def test_no_part_of_a_user_name_is_a_host(text, expected):
    assert match_document("SECURITY.md", text, "o/r")[0].hosts == expected


@pytest.mark.parametrize("text", [
    "Write `<!--` to hide.\n# Threat model\nx",
    "``a ` <!-- `` b\n# Threat model\nx\n-->",
    "Text\n\n    <!--\n\n# Threat model\nx\n-->",
    "The <!-- marker\n# Threat model\nx",
    "<!-- a --> then <!-- b\n# Threat model\nx",
])
def test_a_literal_comment_opening_hides_nothing(text):
    assert [s.heading for s in sections(text)] == ["Threat model"]


@pytest.mark.parametrize("text", [
    "<!--\n# Threat model\nx",
    "  <!-- never closed\n# Threat model\nx",
    "Text <!-- open\n# Threat model\n-->\n",
    "` <!--\n# Threat model\n-->",
    "<pre>\n# Threat model\nx\n</pre>\n",
    '<PRE lang="sh">\n# Threat model\n',
])
def test_hidden_headings(text):
    assert sections(text) == []


def test_headings_after_a_pre_block_count():
    assert [s.heading for s in sections("<pre>a</pre>\n# A\n<pre>\n# B\n</pre>\n# C\n")] == ["A", "C"]


@pytest.mark.parametrize("heading, expected", [
    ('<a name="threat-model"></a>Overview', []),
    ("See https://x.org/code-review", []),
    ("Docs [![b](https://i)](https://x.org/security-policy)", []),
    ("<https://x.org/fuzzing>", []),
    ('<a name="x"></a>Threat model', ["threat-model"]),
    ("<b>Threat</b> model", ["threat-model"]),
    ("[![b](https://i)](https://x.org) Code review", ["code-review-rule"]),
    ("Secure coding standard", ["secure-coding-standard"]),
    ("Secure coding style guide", ["secure-coding-standard", "style-guide"]),
    ("Secure coding and code style", ["secure-coding-standard", "style-guide"]),
    ("Secure coding standards and style guide", ["secure-coding-standard", "style-guide"]),
    ("Coding standard", ["style-guide"]),
])
def test_what_counts_in_a_heading(heading, expected):
    assert list(states("docs/a.md", f"## {heading}\nx")) == expected


def test_a_secure_coding_file_is_no_style_guide():
    assert list(states("docs/secure-coding-standard.md", "x")) == ["secure-coding-standard"]


@pytest.mark.parametrize("path, expected", [
    ("CHANGELOG-2.x.md", False), ("CHANGELOG_V20.md", False), ("docs/release-notes-1.2.md", False),
    ("docs/CHANGELOG.old.md", False), ("docs/history-v3/a.md", False),
    ("docs/changes-we-need.md", True), ("docs/newsletter.md", True),
])
def test_changelogs_with_a_suffix(path, expected):
    assert is_searched(path) is expected


@pytest.mark.parametrize("heading, expected", [
    ("Threat model " + "a " * 138 + "jo.bloggs@example.com", "Threat model " + "a " * 137 + "a"),
    ("Threat model " + "a" * 400, "Threat model"),
    ("Threat model " + "a " * 143 + "b cut", "Threat model " + "a " * 143 + "b"),  # the last word ends at the limit
    ("a" * 400, ""),
])
def test_a_cut_heading_ends_at_a_whole_word(heading, expected):
    assert [s.heading for s in sections(f"# {heading}\nx")] == [expected]


@pytest.mark.parametrize("text", [
    "<!-- a --> `<!--`\n# Threat model\nx\n\n<!-- b -->",
    "<!-- a --> write `<!--` here\n# Threat model\nx\n-->",
    "<!-- ` --> a <!-- b --> `<!--`\n# Threat model\nx\n-->",
])
def test_a_backtick_span_after_a_comment_is_read(text):
    assert [s.heading for s in sections(text)] == ["Threat model"]


@pytest.mark.parametrize("sign", "!$&'*+,;=~()")
def test_a_sign_that_an_at_follows_gives_no_host(sign):
    assert match_document("SECURITY.md", f"https://jo.smith{sign}/x@b.org", "o/r")[0].hosts == ()


@pytest.mark.parametrize("text", [
    "(https://a.org)", "https://a.org, and jo@b.org", "https://a.org;", "https://a.org!x", "https://a.org/?q=jo@b.org",
    "https://a.org,https://a.org",
])
def test_a_sign_without_an_at_after_it_keeps_the_host(text):
    assert match_document("SECURITY.md", text, "o/r")[0].hosts == ("a.org",)


@pytest.mark.parametrize("line", [
    "[//]: # (hidden)", '[//]: # "hidden"', "[comment]: <> (hidden)", "  [note]: # 'hidden'", "[//]: #",
])
def test_a_comment_written_as_a_link_is_hidden(line):
    assert whole_text("a.md", f"Seen.\n{line}\nMore.") == "Seen.\nMore."
    assert whole_text("a.md", f"```\n{line}\n```") == line  # an example of one is shown


@pytest.mark.parametrize("line", ["[a]: https://a.org (title)", "[a]: #part", "[//]: # not hidden", "[a](#)"])
def test_other_links_are_shown(line):
    assert whole_text("a.md", line) == line


def test_a_policy_that_is_only_a_comment_is_empty():
    assert states("SECURITY.md", "[//]: # (Mail us.)") == {"security-policy": "empty"}


def test_comment_blocks_of_asciidoc():
    text = "= Title\nSeen.\n////\nhidden\n/////\nhidden\n////\n// hidden\nMore.\n////\nnever closed"
    assert whole_text("a.adoc", text) == "Seen.\nMore."


def test_code_blocks_can_be_left_out():
    text = "# Security policy\nA\n```\ncode\n```\nB\n<pre>\ncode\n</pre>\nC\n~~~\ncode"
    assert "code" in whole_text("a.md", text)
    assert whole_text("a.md", text, with_code=False) == "\0Security policy\nA\n\nB\n\nC\n"
    assert section_texts("a.md", text, "security-policy", with_code=False) == ["A\n\nB\n\nC\n"]


def test_the_whole_text_is_without_comments_and_front_matter():
    text = "---\nowner: a\n---\n# Threat model\n<!-- hidden -->\nSeen.\n## Deep\nmore\n"
    assert whole_text("docs/threat-model.md", text) == "\0Threat model\n\nSeen.\n\0Deep\nmore"
    assert whole_text("threat.rst", ".. hidden\n\nSeen.") == "Seen."
