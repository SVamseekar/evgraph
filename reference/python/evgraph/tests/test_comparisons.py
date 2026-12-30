import pytest
from growth import SIZE, read_fast

from evgraph.adapters._comparisons import (
    ANALYSIS_TOOLS,
    checksums,
    compare_checksums,
    linked_changes,
    private_reporting,
    tools_named,
)

OWN = "https://github.com/o/r/security/advisories/new"
PVR = "private vulnerability reporting"


@pytest.mark.parametrize("text, said", [
    (f"Use {OWN}.", "named"),
    ("See ../../security/advisories/new", "named"),
    ("Open [a report](security/advisories/new).", "named"),
    ('Go to the [Security tab](../../security), click "Report a vulnerability".', "named"),
    ('Click "Report a vulnerability" on https://github.com/o/r/security.', "named"),
    (f"Report privately via [GitHub]({OWN}), not in public issues.", "named"),
    (f"Please do not open a public issue; use {OWN} instead.", "named"),
    (f"Do not report it in public issues. Instead, use GitHub's {PVR}.", "named"),
    ("Please open a draft security advisory and we will answer.", "named"),
    (f"We use GitHub's [{PVR}](https://docs.github.com/en/code-security).", "named"),
    (f"Do not use {PVR}. Use {OWN}.", "named"),
    (f"Please use [GitHub]({OWN}) rather than opening a public issue.", "named"),
    (f"Use {PVR} instead of a public GitHub issue.", "named"),
    (f"Use {PVR} and not through public channels.", "named"),
    (f"We use email rather than {PVR}.", "unclear"),
    (f"We do not use {PVR}.", "unclear"),
    ("Private vulnerability reporting is not enabled.", "unclear"),
    ("Private vulnerability reporting: disabled", "unclear"),
    ("Private vulnerability reporting is, unfortunately, not enabled.", "unclear"),
    (f"We do not, at this time, use {PVR}.", "unclear"),
    ("Private vulnerability reporting is turned off for this repository.", "unclear"),
    (f"We plan to enable {PVR}.", "unclear"),
    (f"Use {PVR}, if enabled.", "unclear"),
    ("Private vulnerability reporting: not enabled on this public repository.", "unclear"),
    (f"Please do not use:\n- {PVR}\n- the forum", "unclear"),
    ("Use https://github.com/x/y/security/advisories/new.", "elsewhere"),
    (f"Report it upstream with {PVR}: https://github.com/x/y/security/advisories/new", "elsewhere"),
    ('Click "Report a vulnerability" at https://github.com/x/y/security.', "elsewhere"),
    ("The fix is developed in a private security advisory draft.", None),
    ("We will then open a draft security advisory to prepare the fix.", None),
    ("The maintainers will create a security advisory.", None),
    ("To report a vulnerability, read https://github.com/o/r/security/policy.", None),
    ("Do not report a vulnerability like https://github.com/o/r/security/advisories/GHSA-1234.", None),
    ("To report a vulnerability, see https://notgithub.com/o/r/security.", None),
    (f"\0{PVR.title()}\nMail us.", None),
    ("Mail us.", None),
])
def test_private_reporting(text, said):
    assert private_reporting(text, "o/r") == said


@pytest.mark.parametrize("text, said", [
    ("See ../../security/advisories/new", "unclear"),
    ('Use the [Security tab](../../security), click "Report a vulnerability".', "unclear"),
    ("See https://github.com/o/r/security/advisories/new", "named"),
    ("See https://github.com/o/.github/security/advisories/new", "elsewhere"),
    (f"Use {PVR}.", "named"),
])
def test_a_relative_link_in_the_owners_policy_can_lead_elsewhere(text, said):
    assert private_reporting(text, "o/r", of_owner=True) == said


ELSEWHERE_LINK = "https://github.com/o/r/security"


@pytest.mark.parametrize("text", [
    # How maintainers publish a fix.
    "Email security@o.org. We will confirm the problem, prepare a fix and create a GitHub security advisory.",
    "Email us. We will fix it, create a security advisory and request a CVE.",
    "Email us. We'll work on a fix and submit a security advisory.",
    "Email us. When the fix is ready, we publish a release and open a security advisory.",
    "We aim to open a security advisory within 7 days.",
    "Core developers will open a security advisory.",
    "1. Mail us.\n2. We confirm.\n- Create a draft security advisory\n- Release the fix",
    "1. Mail us.\n2. Create a draft security advisory.",
    # A list of what not to use.
    f"Do not report through public issues, discussions, or {PVR}.",
    f"Please do not report vulnerabilities via GitHub issues, pull requests or {PVR}; mail us.",
    f"Please do not use GitHub issues, discussions, or {OWN} for reports. Email us.",
    "Please do not file a public issue, or open a security advisory. Mail us.",
    f"Don't use public channels, {PVR} included.",
    # Not there, not yet, or not any more.
    "Private vulnerability reporting is currently off.",
    "Private vulnerability reporting has been removed.",
    "Private vulnerability reporting is coming soon.",
    "Private vulnerability reporting may be enabled later.",
    f"Once {PVR} is enabled we will link it here.",
    f"Avoid {PVR}.",
    f"We stopped using {PVR}.",
    f"We used to accept reports via {PVR}.",
    f"Report by email, and {PVR} is deprecated.",
    "Private vulnerability reporting.",
    # Taken back in the next sentence.
    f"Use {PVR} rather than a public issue. It is disabled.",
    f"Use {OWN}. This is not enabled yet.",
    "Private vulnerability reporting.\nNot enabled.",
    # A denial that reaches over a comma or an "or".
    f"Do not use public issues or {OWN}.",
    f"Please do not report vulnerabilities via public issues or {OWN}. Email us.",
    f"Please do not use GitHub issues or [private reporting]({OWN}); email security@o.org.",
    f"Do not report through public issues, email, or {PVR}.",
    f"Please do not use issues, email or {PVR}.",
    f"Do not report vulnerabilities via issues, e-mail, or {OWN}.",
    f"Do not use issues, open discussions, or {PVR}.",
    f"Do not, under any circumstances, use {PVR}.",
    # Someone else opens the advisory.
    "To report a vulnerability, mail us; a maintainer will then open a draft security advisory.",
    "Please allow us time: a maintainer will create a security advisory.",
    "To report a vulnerability, email us and the project will open a security advisory.",
    "Please email us, and the security lead will create a security advisory.",
    f"To report a vulnerability, email us. {PVR.capitalize()} will be enabled soon.",
    f"We hope to have {PVR} enabled soon.",
    f"Email is preferred over {PVR}.",
    f"Please prefer email over {PVR}.",
    f"We are working on getting {PVR} enabled.",
    f"We only accept email, {PVR} is closed.",
    f"Please don't email us, open an issue or use {OWN}.",
    f"{PVR.capitalize()} is kept for internal use.",
    f"| Feature | State |\n| {PVR} | Not enabled |",
    f"Use {OWN}. We have disabled it.",
    f"Use {PVR}. Unfortunately it is not enabled.",
])
def test_no_request_without_doubt_is_not_named(text):
    assert private_reporting(text, "o/r") != "named"


@pytest.mark.parametrize("text", [
    f"Please do not hesitate to report it at {OWN}.",
    f"Do not create a public issue but use {OWN}",
    f"Please use {OWN}, and we will respond within 3 days, no later than a week.",
    f"Use {OWN}. It keeps the report private.",
    "**Preferred contact:** open a private security advisory on the GitHub repository",
    "We take security seriously; please open a security advisory.",
    "If you find a vulnerability, open a draft security advisory.",
    f"OpenSSF Scorecard leverages GitHub's {PVR}.",
    f"For other concerns, use this repository's [advisory flow][{PVR}].",
    f"Please do not open a public issue, instead report it with {PVR}.",
    f"Use {OWN}. This way the details are not disclosed before a fix.",
    f"Please use {OWN}. This ensures no one else sees it.",
    f"Do not file issues, always use {OWN}.",
    f"Do not open a public issue, privately report it at {OWN}.",
    f"Use {OWN}. We reply as soon as we can.",
    "Preferred contact: open a security advisory.",
    "To report a vulnerability, open a security advisory.",
    "- You can open a private security advisory.",
    f"| Feature | State |\n|---|---|\n| {PVR} | **Enabled** |\n| Forks | Not enabled |",
])
def test_a_plain_request_is_named(text):
    assert private_reporting(text, "o/r") == "named"


def test_a_heading_ends_a_sentence_and_is_no_part_of_one():
    assert private_reporting("We do not\n\0Private vulnerability reporting\nanswer mail.", "o/r") is None
    assert private_reporting(f"Do not wait\n\0Next\nUse {PVR}.", "o/r") == "named"


def test_only_whole_addresses_of_this_repository_are_links():
    text = (
        "#4, o/r#5, [PR #1](https://github.com/x/y/pull/1), https://github.com/o/r/pull/15, "
        "https://github.com/O/R/issues/7#c, https://github.com/o/r/pull/15/files, https://github.com/o/r/pull/0, "
        "https://github.com/o/r/pull/8a, https://github.com/o/r.js/pull/9, github.com/o/r/pull/3"
    )
    assert linked_changes(text, "o/r") == (15, 7)


def test_tools_named():
    assert tools_named("Run codeql and `gosec`, not semgrep-like tools.") == ("CodeQL", "gosec")
    assert tools_named("[bandit](x), Snyk\nCode, Semgrep") == ("Semgrep", "Snyk Code", "Bandit")
    assert tools_named("See github/codeql-action and Snyk.") == ()
    assert ANALYSIS_TOOLS == ("CodeQL", "Semgrep", "Snyk Code", "Bandit", "gosec")


A, B = "a" * 64, "b" * 64
CERTUTIL_END = "CertUtil: -hashfile command completed successfully.\r\n"


@pytest.mark.parametrize("name, text, stated", [
    ("SHA256SUMS", f"{A}  dist/x.zip\n{B.upper()} *y.zip\n", {"x.zip": {A}, "y.zip": {B}}),
    ("sums.txt", f"\ufeff# sums\nSHA256 (x.zip) = {A}\nSHA2-256(y.zip)= {B}\n", {"x.zip": {A}, "y.zip": {B}}),
    ("x.zip.sha256", f"{A}\n", {"x.zip": {A}}),
    ("x.zip.sha256", f"SHA256 hash of x.zip:\r\n{A}\r\n{CERTUTIL_END}", {"x.zip": {A}}),
    ("sums", f"SHA256 hash of file C:\\out\\x.zip:\r\n{' '.join(['aa'] * 32)}\r\n{CERTUTIL_END}", {"x.zip": {A}}),
    ("SHA512SUMS", f"{'c' * 128}  x.zip\n", None),
    ("sums.txt", f"SHA3-256 (x.zip) = {A}\n", None),
    ("B3SUMS", f"{A}  x.zip\n", None),
    ("x.zip.blake3", f"{A}  x.zip\n", None),
    ("blake3-1.0.zip.sha256", f"{A}\n", {"blake3-1.0.zip": {A}}),
    ("SHA256SUMS", f"{A}\n", None),
    ("x.zip.sha256", f"{A}\n{B}\n", None),
    ("sums", f"{A}  x\n" * 5_001, None),
    # Two folders: neither value speaks about the release file of that name.
    ("SHA512-256SUMS", f"{A}  x.zip\n", None),
    ("x-sha512_256.txt", f"{A}  x.zip\n", None),
    ("ripemd256sums", f"{A}  x.zip\n", None),
    ("sums", f"## BLAKE3\n{A}  x\n## SHA256\n{B}  y\n## SHA3-256\n{A}  z\n", {"y": {B}}),
    ("sums", f"{A}  arm/x\n{B}  amd/x\n{A}  y\n", {"arm/x": {A}, "amd/x": {B}, "y": {A}}),
    ("sums", f"{A}  arm/x\n{A}  amd/x\n", {"x": {A}}),
    ("sums", f"{A}  ./x\n{B}  x\n", {"x": {A, B}}),
    ("sums", f"{A}  x\n{B}  old/x\n", {"x": {A}, "old/x": {B}}),
])
def test_checksums(name, text, stated):
    assert checksums(name, text) == stated


def test_compare_checksums():
    digests = {"x": f"sha256:{A}", "y": f"sha256:{A}", "z": None, "sums": f"sha256:{B}"}
    found = compare_checksums("sums", {"x": {A}, "y": {B}, "z": {A}, "gone": {A}, "sums": {A}}, digests)
    assert (found.agree, found.differ, found.unknown) == (("x",), ("y",), 1)


def test_a_file_with_two_values_differs():
    found = compare_checksums("sums", {"x": {A, B}}, {"x": f"sha256:{A}"})
    assert (found.agree, found.differ) == ((), ("x",))


def filled(piece):
    return lambda size: piece * (size // len(piece) + 1)


@pytest.mark.parametrize("piece", [
    "not a, private ", "[", "](", "](../", "../", "\n", "\n ", " \n", "a. A", "- a:\n", "github.com/", "http://",
    "we will ", "we will open a security advisory ", "open a security advisory, ", "report a vulnerability, ",
    f"not public, {PVR}, ", "if ", "plan ", " - ", "rather than a ", "instead of ", "please ", "kindly ",
    "Use it. It is ", "# blake3\n", ": ", ":1.", "to report: ", "for a, ",
])
def test_reading_a_policy_takes_time_that_grows_with_it(piece):
    read_fast(lambda size: private_reporting(filled(piece)(size), "o/r"))


# Some patterns are only tried on a part of a sentence that holds a mention.
@pytest.mark.parametrize("end", [PVR, OWN], ids=["words", "link"])
@pytest.mark.parametrize("piece", ["kindly ", "please ", "quickly ", "but ", "but, "])
def test_reading_words_before_a_mention_takes_time_that_grows_with_them(piece, end):
    assert private_reporting(piece * 24 + end, "o/r")
    read_fast(lambda size: private_reporting(filled(piece)(size) + end, "o/r"))


@pytest.mark.parametrize("piece", ["https://github.com/o/r/pull/", "https://github.com/o/r/pull/1 ", "Snyk ", "-"])
def test_reading_links_and_tools_takes_time_that_grows_with_the_text(piece):
    read_fast(lambda size: (linked_changes(filled(piece)(size), "o/r"), tools_named(filled(piece)(size))))


@pytest.mark.parametrize("text", [
    lambda n: f"{A}  {'b ' * 40}\n" * (n // 150),
    lambda n: f"{A}{' ' * 900}x\n" * (n // 1_000),
    lambda n: "SHA256 (" + ")" * n,
    lambda n: "SHA256 hash of x:\n" * (n // 18),
    lambda n: "".join(f"{A}  {i}/x\n" for i in range(min(n // 72, 5_000))),
    lambda n: "a " * n,
], ids=["names", "spaces", "brackets", "headers", "folders", "one-line"])
def test_reading_checksums_takes_time_that_grows_with_them(text):
    read_fast(lambda size: checksums("sums", text(size)), SIZE)
