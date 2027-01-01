"""A GitHub release adapter, conforming to APS-Core v0.1.

Maps one published release to the commits it brought, the pull requests those
commits were merged through, and the reviews and checks GitHub recorded for
them. It reads GitHub, and PyPI and npm only if `package_sites` of the source is
set. It never writes, and raises AdapterError instead of
returning a graph built from an incomplete read. If GitHub refuses an optional
read, the graph is built without it and says so.

The target release is linked by LOOKED_AT to one Lookup node per place, whose
result is "looked", "incomplete", "did-not-look", "unclear" or "not-allowed", so that
missing evidence can name where it was searched for. "incomplete" means that GitHub sent
only part of the list of files, or what the text on the place says. "unclear" means that
GitHub refused nothing, but its answer does not settle the question. "not-allowed"
means that GitHub did not show it to this token; "missing_permission" is added only
when GitHub says that the token lacks a permission.

In the lookup "files", "test_folders" holds the folders in the top folder that have a usual name for tests, and
"test_folders_not_followed" the links and submodules there with such a name.

For a framework report the release is also linked by HAS_FILE to one File node per
kind of document or file that was recognized: in the repository at the release, on
the release, or in the owner's .github repository. Its "as_of" is "release", or
"scan" for what may have changed since the release.

A threat model in the repository is linked by TEXT_LAST_CHANGED_IN to the commit that
last changed its text, and that commit by MERGED_THROUGH to its pull request. The
commit is named only if it made the text that the release has, did not only move the
file, and did not come through a pull request that left the text as it was. If the
release did not bring it, no INCLUDES edge leads to it, and the checks of a pull
request read only for it are not recorded. If the previous release has the commit under
another id, the search goes on from that one. "changes_looked_at" is 30 if none of the
newest 30 commits of the file changed the text, and 0 for a threat model after the
third, which is not looked at. With neither the edge nor this attribute, evgraph could
not tell which commit it was.

A framework report also looks at these places:

- "branch-rules": the rules of the branch that most pull requests of the release were merged
  into, or of the default branch if there are none, from rulesets and classic protection
  together. "not-allowed" means that not all of them were shown; a rule that was seen is
  recorded all the same, and 0 and false then mean "not seen". "unclear" means the same for
  approvals and code owners only: GitHub did not say what a rule about pull requests asks for.
  "pull_request" is null if evgraph
  could not tell: GitHub does not say whether classic protection asks for a pull request.
- "required-checks": what the rules of the same "branch" require: "checks", the names of the status checks, and
  "code_scanning_tools", the tools whose results a code scanning rule names. "not-allowed" means that not all rules
  were shown, or that GitHub left out which checks one requires; what was seen is recorded all the same. "unclear"
  means that a rule came without its list, or that one requires whole workflows, which are not recorded. "other_jobs"
  holds the names among "checks" that do not tell which job is meant: a job without a tool of evgraph's list can have
  the name too, in some workflow file at the release that evgraph could read, or two required names look equal without
  what is removed from texts. A job whose name in the file is only an expression counts only if no job with such a
  tool has the name as it is written. The jobs of a file that only other workflows can start do not count, because
  GitHub names them after the calling job. Names that were not compared, because there are too many names and jobs,
  are in "other_jobs" too.
- "tag-rules": the types of the rules that apply to the tag. "unclear" means that the
  repository has rulesets for tags, but GitHub lists no rule for this tag.
- "signatures": who signed the commits of the release, counted from GitHub's own check, and
  what that check shows for the tag. "tag_signature" is "verified", "unsigned", "unverified" for a
  signature that GitHub could not verify, "unchecked" if its check failed or is pending, "not-said",
  or null for a tag without its own object.
- "environments": how many there are, and the types of the rules of the protected ones.
  "unclear" counts those for which GitHub did not say whether they have rules.
- "private-reporting": whether private vulnerability reporting is switched on.
- "attestations": "files" of the release, "asked" with an answer from GitHub, "refused" by
  GitHub, "listed" with an attestation, and the number of files for each type. "did-not-look" means that GitHub gives a
  digest for none of the files. At most 100 files are asked about.

- "advisories": the "count" of published security advisories of the repository.
- "alerts": how many Dependabot alerts are "fixed" and "dismissed", when the "last" of them was handled
  and when the "last_fixed" was. A date is null if there is none or GitHub left one out. Open alerts are
  neither asked for nor recorded, also not that there are any: if GitHub sends one, the scan stops
  with an error that holds nothing from it. Of a handled alert nothing else is recorded. If the token
  lacks the permission, "optional_permission" names it, and not "missing_permission".
- "updates": the merged pull requests of the release by Dependabot or Renovate. The PullRequest node of
  each has "update_by", and "update_kinds" with "components", "workflows", both or neither, by the names
  of its files. "update_files_incomplete" is true if evgraph did not see all of them, as it reads the
  first 100. A person's account with the name of such a bot does not count.
- "security-tools": which tools of evgraph's list the workflow files at the release name, and what became of
  them in the workflow runs that GitHub lists for the released commit. "runs" is the number of these runs, or
  null if GitHub did not show them. "named" holds one entry for each file and tool: "tool", "kind", "workflow",
  "run_listed" for whether GitHub lists a run of that file for the commit (null if GitHub did not show that), and
  "callable" for whether other workflows can call the file, in which case its tool can have run without a run of
  the file. "incomplete" means that the list of files was cut, that the commit has more runs than the 1,000 that
  GitHub lists, or that something was not read: "unread_workflows" counts files that evgraph could not read, and
  "unread_runs" the runs of a workflow with a tool whose jobs it did not read. It reads the newest 10 of each
  workflow, scheduled ones after all others. "default_setup_listed" says whether GitHub lists a run of CodeQL's
  default setup for the commit (null if GitHub did not show that); such a setup has no file, and GitHub does not mark
  its scheduled runs.
  "list_version" is the date of the list. GitHub deletes old runs and their steps after some time, so
  "older_than_90_days" says whether the release was published more than 90 days before the scan.

- "scheduled-tools": the newest completed scheduled run of each workflow file at the release that names a tool of the
  list and a schedule, as of the scan. "schedules" holds one entry for each of these files and tools: "tool",
  "kind", "workflow", and "run_listed" for whether GitHub lists such a run (null if GitHub did not show that).
  "called" holds the tools that a file with a schedule names only through others: "called_by" is the file with the
  schedule, whose runs are not asked for, and "workflow" the file with the "tool" that it can start, directly or
  through further files. "not-allowed" means that GitHub did not show the scheduled runs of a file, or the jobs of
  one. "incomplete" means that the list of files was cut, that evgraph could not read a workflow file, at the
  release or at the commit of a scheduled run, or that more than 20 files have a tool and a schedule: evgraph asks
  for the runs of the first 20, and "schedules" has only these.

Seven lookups compare a document, a file or a package with another record. evgraph compares only what it could read.
Hidden comments in documents do not count.

- "policy-comparison": whether a security policy asks for reports through GitHub's private reporting. "policies" is
  how many were read, in the repository or in the owner's .github repository. "says" is "named" if one asks for it,
  "unclear" if one mentions it and evgraph could not tell whether it asks for it, "elsewhere" if one links to that of
  another repository only, or null. "path" and "repo" are those of the policy that "says" rests on. "did-not-look"
  means that a policy was not read, and none that was read is "named". "as_of" is "scan" only if
  the owner's repository was asked and there is a result. The setting is in "private-reporting".
- "checksum-comparison": the SHA-256 values in the checksum "files" of the release against those that GitHub recorded.
  "read" counts the files that stated a SHA-256; "incomplete" means that others did not, or were not read: evgraph
  downloads at most 30, none above 1 MB. "agree" is the number of release files for which every value stated is the
  recorded one, "differ" the names of those for which one is not. "unknown" counts the names, for each checksum
  file, that are on no file of the release. "release_files" counts all files of the release.
- "sbom-comparison": the components in the SBOM "files" of the release, all put together, against the versions in the
  lockfiles in the top folder. "read" counts the files that evgraph could read: CycloneDX, SPDX 2 or Syft, in JSON.
  "incomplete" means that others were not read: evgraph downloads at most 20, none above 10 MB, 40 MB together, and
  none if it read no lockfile. "did-not-look" means that it downloads none of them for their size or form, and so read
  no lockfile either. "locked" holds the paths of the lockfiles that were compared, one for each language: go.mod,
  npm-shrinkwrap.json or package-lock.json, Cargo.lock, poetry.lock or uv.lock. If the top folder has both files of a
  language and evgraph could read both, only the first of them is compared, in this order, and the other is not named.
  "unread_lockfiles" holds the names of others in the top folder that evgraph knows and did not read, for any reason,
  and "refused_lockfiles" those of them that GitHub did not show. "unread_languages" holds one entry for each language
  of the SBOM with a lockfile in the top folder that is of one of these six kinds and was not read, also if another
  lockfile of the language was compared: "language", "lockfiles" for the names of the unread ones, "components" for
  how many the SBOM has with an exact version, and "no_version" for how many it has only without one; what the SBOM
  says that it is about and Go's standard library do not count. "languages" holds one entry for each language that
  both have: "language", "lockfile", "lockfiles" for how many of that language the repository has in all folders, and
  five numbers of components: "agree", "other_version" if the lockfile has the name with other versions only,
  "not_locked" if it has no entry with the name, "no_version" if the SBOM names no exact version, and "not_compared"
  if the lockfile does not settle the version: it has the package from a folder or without an exact version, it is the
  version of a Go module before a replacement, or the lockfile has another version under the name of the project or of
  a member of its workspace. "examples" names at most 3 of "other_version" and "not_locked", in this order. The
  project itself, the members of its workspace and Go's standard library are left out, unless the lockfile has the
  name from elsewhere too. What the SBOM says that it is about is also left out if the lockfile does not have that
  name. A replaced Go module has the new version under both names.
  Cargo.lock does not tell members from other crates in a folder: they are left out in the version that it names, and
  else "not_compared".
- "code-owner-comparison": who owns the files of the pull requests that somebody approved, by the CODEOWNERS file at the
  release. A pull request may have been approved under an earlier version of it. "path" is that of the file, or null.
  "did-not-look" means that evgraph did not read the file, or that it has more than 5,000 lines. "pulls" holds one
  entry for each pull request with an approval, whether or not the approval counts, and none if the file names no
  owner: its "number", "files_shown" for whether GitHub showed its files, "complete" for whether evgraph compared all of
  them, and "groups", one for each list of owners that some of its files have. A group has the
  number of these "files", whether "teams" and "email_addresses" are among the owners, whether the one who opened the
  pull request is ("author_is_owner"), and as "reviewers" those owners who reviewed the pull request in any way. Other
  owners are not named. Files without an owner are in no group. "incomplete" means that one entry is not "complete": evgraph
  reads the first 100 files, it stops if the patterns take too much time, and it leaves out a file if GitHub's
  documentation does not settle whether the line that decides holds it, as for one that begins with "!".
- "coding-standard-comparison": "tools" holds a code analysis tool of evgraph's list and the path of the secure
  coding standard that names it, for each pair. "standards" is how many were read. "did-not-look" means that one was
  not read, and those that were read name no tool. The runs of the tools are in "security-tools".
- "decision-comparison": the pull requests of this repository that security decision records link to. "records" is how
  many were read, "linked" how many different issues and pull requests they link to. "merged", "not_merged" and
  "only_record" hold a number and the path of a record that links to it, for each pair. A merge after the release
  does not count. "only_record" means that the merged change held nothing but such records. "not_shown" counts the
  numbers for which GitHub showed no pull request or no complete list of its files. An issue, or a number that does
  not exist, is in none of them. "did-not-look" means that a record was not read, and "incomplete" that more than 20
  numbers are linked: evgraph looks up the first 20.
- "package-sites": what PyPI and npm list about the package of the release. "did-not-look" means that the scan was not
  asked to read them. Then no request went there, and no file was read for it. "files" holds which of pyproject.toml and
  package.json are in the top folder, and "unread_files" those of them that evgraph could not read: a link, one that is
  too large or did not come, or one with a form that evgraph does not read for certain. "incomplete" means that there
  is such a file, or that GitHub sent only part of the list of files and one of the two is not in it. "packages" holds
  one entry for each file that names a package with the version of the tag: "site", "name", "version", and as
  "result" what the site answered. "absent" means that it shows no such version, "no-provenance" that it lists none,
  "unreadable" that the answer has an unknown form or that all provenance in it is about something else. With
  "published", "repositories" holds the repositories on GitHub that the provenance names, "other_origins" other origins
  in words, and "commits" the commits that npm's provenance names. "all_read" is false if evgraph could not read some of
  the provenance. "files" is how many files the version has on the site, "asked" about how many of them evgraph asked,
  at most 20, and "with_provenance" for how many of these it read provenance. evgraph checks no signature: these are the
  words of the sites. "as_of" is there only if a site was asked.

The release is linked by HAS_TOOL_RUN to one ToolRun node per step that names such a tool, in a job that GitHub
recorded for the released commit. If the recorded steps do not tell which job of the file it was, there is one
node for each tool of the jobs that it can be. It is linked by HAS_SCHEDULED_TOOL_RUN to the same nodes for the
newest scheduled runs. These have "scheduled" true and "as_of" "scan", and are judged with the workflow file at the
commit of the run, which can name other tools than the one at the release. A run on the released commit that is also
the newest scheduled one has both nodes. "kind" is "code-analysis", "dependency-scanning" or
"security-testing", "run_started_at" is when the run was created, also if it ran again later, "started_at" is the
start of the job, and "result" is one of these:

- "finished": the step succeeded, and nothing in the file shows that a failure would be hidden or that the
  tool looked at something else than the code of the commit. It does not say whether the tool found something.
- "failed": the step failed. That can be the tool, or something else in the same step.
- "not-run": the step was skipped or cancelled, or its job was, and GitHub shows no conclusion of the step.
- "running": GitHub had recorded no conclusion yet.
- "other-code": the step succeeded, but it may have looked at something else than the released code: the run was for
  an event such as a pull request, the job checks out another commit or repository, no step before this one checked
  out this repository, or the tool looks at an image, a list of parts or an address.
- "unclear": the step succeeded, but the file may hide a failure, or GitHub gave the step another conclusion, or
  the recorded steps did not match the file in exactly one way, or there are no steps and the recorded job can be
  one that does not name the tool.
- "steps-deleted": GitHub shows no steps of the job, although it ended and was not skipped or cancelled.

GitHub's default setup of CodeQL has no file. Its jobs are judged by their own conclusion, and "workflow" is then
"dynamic/github-code-scanning/codeql". One that succeeded for a pull request is "other-code". The default setup has
no entry in "named", and none in "schedules", because GitHub does not record its runs as scheduled ones.

The release is linked by HAS_ADVISORY to one Advisory node per published advisory: "ghsa_id", "severity"
(null if none is published), "published_at", "fixed_versions", "released" and "database". "fixed_versions"
holds the versions that the advisory names as fixed, as it writes them: numbers of two or more parts, but none
behind "<", "<=", "≤" or ">", and none that cannot be read whole, such as 1.2.x. "released" holds the tags of the
published releases with one of these numbers; 1.2 and 1.2.0 are the same number. "database" compares the advisory
with the record of the same id in GitHub's reviewed database: "agrees" on severity and, where one is
named, on a fixed version, "differs", "absent" if no current record was found under the packages that the
advisory names (a withdrawn one does not count, and the database is asked by package), "nothing" if there
is no severity or no clear version to compare, or neither a record nor a package that can be asked about, or
"not-allowed" if GitHub did not show the database. All of this is as of the scan.

The target release then also says whether it is immutable, or null if GitHub did not.

Usernames are recorded; email addresses never are. Code owners are counted, and named only if they reviewed.
The graph of a private repository contains private information.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from evgraph.adapters._github_client import GitHubError
from evgraph.adapters._github_comparisons import Comparisons, SbomComparison
from evgraph.adapters._github_files import MAX_CHANGES, FilesRead, FoundFile
from evgraph.adapters._github_records import SettingsRead, VulnerabilitiesRead
from evgraph.adapters._github_release_data import CheckInfo, ReleaseInfo, ReleaseSnapshot, fetch_release
from evgraph.adapters._github_tools import ToolRun
from evgraph.adapters._package_sites import PackageSiteError, SiteAnswer, SiteClient
from evgraph.adapters._sbom import SbomCompared
from evgraph.adapters._security_tools import LIST_VERSION
from evgraph_core import (
    AdapterError,
    AdapterInvocation,
    Assumption,
    EvidenceEdge,
    EvidenceGraph,
    EvidenceLevel,
    EvidenceNode,
)

ADAPTER_NAME = "evgraph-adapter-github-release"
ADAPTER_VERSION = "0.1.0"
EVIDENCE_LEVEL = EvidenceLevel.STRUCTURAL
EXTRACTION_METHOD = "github api read"
SUPPORTED_SOURCE_KINDS = ["github-release"]
ASSUMPTIONS = [
    Assumption(
        id="GHR-001",
        statement=(
            "whether a reviewer can push is what GitHub reports at the time of the scan, "
            "not what it was when the review was made"
        ),
    ),
    Assumption(
        id="GHR-002",
        statement=(
            "two commits with an equal git tree and an equal first message line are the same content "
            "under a new commit id"
        ),
    ),
    Assumption(
        id="GHR-003",
        statement="a co-author that GitHub cannot link to an account is not considered",
    ),
    Assumption(
        id="GHR-004",
        statement=(
            "commit author names and commit dates are not used as evidence, because whoever makes "
            "the commit can set them to anything"
        ),
    ),
    Assumption(
        id="GHR-005",
        statement=(
            "a document is recognized by its file name or a heading, in English; "
            "whether its content is right or complete is not judged"
        ),
    ),
    Assumption(
        id="GHR-006",
        statement=(
            "branch rules are those of the branch that most pull requests of the release were merged into, "
            "or of the default branch if there are none, at the time of the scan"
        ),
    ),
    Assumption(
        id="GHR-007",
        statement=(
            "a security tool is recognized by a known action or command in a workflow file, together with "
            "GitHub's record of that step; a tool outside evgraph's list is not recognized"
        ),
    ),
]

_LANGUAGES = {"golang": "Go", "npm": "npm", "cargo": "Rust", "pypi": "Python"}
_MAX_EXAMPLES = 3

# GitHub deletes what it holds about old workflow runs after some time. For logs its default is 90 days.
_RUNS_MAY_BE_DELETED = timedelta(days=90)

# A character of a domain label: ASCII letters, digits, "_" and "-", and anything beyond ASCII except spaces
# and general punctuation. "\w" alone misses the combining marks that many scripts are written with.
_LABEL = r"[^\x00-,./:-@\[-^`{-\x7f\s\u2000-\u206f]"
_DOMAIN = rf"(?:{_LABEL}+\.)+[^\W\d_]{_LABEL}+"
# Two unusual forms that hold a separator themselves: "jo bloggs"@example.com and jo@[10.0.0.1].
_QUOTED_ADDRESS = re.compile(
    rf'"[^"]*"@{_DOMAIN}'
    r'|[^\s@]{1,64}@\[[0-9A-Za-z]{1,45}[.:][0-9A-Za-z.:]{1,255}\]'
)
_OTHER_AT_SIGNS = str.maketrans({"\uff20": "@", "\ufe6b": "@"})
# A word is what stands between spaces, brackets, quotes and separators. A word holding an address is
# removed whole, so addresses joined by other signs cannot survive.
_WORD = re.compile(r"[^\s<>()\[\]:;,\"']+")
# The last label starts with a letter, so package versions such as api@1.4.0 are kept.
_ADDRESS = re.compile(rf"[^@]@{_DOMAIN}")
# Control, invisible formatting (which can reorder text on screen), surrogates, line and paragraph separators.
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


@dataclass(frozen=True)
class GitHubReleaseSource:
    """Which release to scan. `tag` defaults to the latest one, `since` to the release before it.

    `extended` also records the places a framework report asks about. With `package_sites` these include
    PyPI and npm.
    """

    repo: str
    tag: str | None = None
    since: str | None = None
    extended: bool = False
    package_sites: bool = False


def _visible(value: str) -> str:
    return "".join(c for c in value if unicodedata.category(c) not in _UNSAFE_CATEGORIES)


def clean_text(value: str) -> str:
    """The first line of a text from GitHub, without control characters or email addresses."""
    lines = value.lstrip().splitlines()
    line = _visible(lines[0]).translate(_OTHER_AT_SIGNS) if lines else ""
    line = _QUOTED_ADDRESS.sub("[email removed]", line)
    return _WORD.sub(lambda word: "[email removed]" if _ADDRESS.search(word[0]) else word[0], line)


def _shown_tag(tag: str) -> str:
    # A tag with invisible characters is shown percent-encoded, so it cannot pass for another tag.
    return tag if _visible(tag) == tag else quote(tag)


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _file_page(path: str, commit: str) -> str:
    # A path that is not shown as it is, perhaps for an email address in it, must not be in the address either.
    return f"blob/{commit}/{quote(path)}" if clean_text(path) == path else f"tree/{commit}"


def _file_attributes(file: FoundFile, as_of: str) -> dict:
    attributes: dict = {"kind": file.kind, "path": clean_text(file.path), "state": file.state, "as_of": as_of}
    if file.heading is not None:
        attributes["heading"] = clean_text(file.heading)
    for name, values in (("details", file.details), ("hosts", file.hosts)):
        if values:
            attributes[name] = [clean_text(value) for value in values]
    return attributes


def _sbom_attributes(found: SbomComparison) -> dict:
    return {
        "files": found.files,
        "read": found.read,
        "locked": sorted(found.locked.values()),
        "unread_lockfiles": [clean_text(name) for name in found.unread_lockfiles],
        "refused_lockfiles": [clean_text(name) for name in found.refused_lockfiles],
        "languages": [
            _language_attributes(each, found.locked[each.kind], found.lockfiles[each.kind]) for each in found.compared
        ],
        "unread_languages": [
            {
                "language": _LANGUAGES[each.kind],
                "lockfiles": list(each.lockfiles),  # fixed names
                "components": each.components,
                "no_version": each.no_version,
            }
            for each in found.unread_languages
        ],
    }


def _package_attributes(answer: SiteAnswer) -> dict:
    texts = ("repositories", "other_origins", "commits")
    return {
        **asdict(answer),
        "name": clean_text(answer.name),
        "version": clean_text(answer.version),
        **{field: [clean_text(value) for value in getattr(answer, field)] for field in texts},
    }


def _shown_name(name: str) -> str:
    """The whole name on one line, so that it is not cut to its first line and cannot be empty."""
    return clean_text(" ".join(name.split())) or "[no readable name]"


def _language_attributes(compared: SbomCompared, lockfile: str, lockfiles: int) -> dict:
    return {
        "language": _LANGUAGES[compared.kind],
        "lockfile": lockfile,
        "lockfiles": lockfiles,
        "agree": compared.agree,
        "other_version": len(compared.other_version),
        "not_locked": len(compared.not_locked),
        "no_version": compared.no_version,
        "not_compared": compared.not_compared,
        "examples": [
            f"{_shown_name(name)} {clean_text(version)}"
            for name, version in (*compared.other_version, *compared.not_locked)[:_MAX_EXAMPLES]
        ],
    }


class GitHubReleaseAdapter:
    """APS-Core §3.1 Adapter."""

    name = ADAPTER_NAME
    version = ADAPTER_VERSION
    evidence_level = EVIDENCE_LEVEL
    extraction_method = EXTRACTION_METHOD
    assumptions = ASSUMPTIONS
    supported_source_kinds = SUPPORTED_SOURCE_KINDS

    def scan(self, client: Any, source: GitHubReleaseSource) -> EvidenceGraph:
        """`client` offers get, get_all, graphql and release_file, as GitHubClient does."""
        sites = SiteClient() if source.package_sites else None
        try:
            snapshot = fetch_release(client, source.repo, source.tag, source.since, source.extended, sites)
        except (GitHubError, PackageSiteError) as exc:
            raise AdapterError(self.name, self.version, str(exc)) from exc
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise AdapterError(
                self.name, self.version, "GitHub sent an unexpected answer. Run the command again later."
            ) from exc
        return _Builder(snapshot, source.extended).build()


class _Builder:
    def __init__(self, snapshot: ReleaseSnapshot, extended: bool) -> None:
        self.snapshot = snapshot
        self.extended = extended
        self.observed_at = datetime.now(timezone.utc)
        self.nodes: dict[str, EvidenceNode] = {}
        self.edges: list[EvidenceEdge] = []

    def build(self) -> EvidenceGraph:
        found = self.snapshot.range
        target = self._release(found.release, is_target=True)
        if found.previous is not None:
            self._edge(target, "PRECEDED_BY", self._release(found.previous, is_target=False))

        pulls = (*self.snapshot.pulls, *self.snapshot.design_pulls)
        pull_ids = {pull.number: f"pull_{pull.number}" for pull in pulls}
        for commit in found.commits:
            node = self._commit(commit.sha, commit.subject)
            self._edge(target, "INCLUDES", node)
            if commit.sha in found.same_content:
                self._edge(node, "SAME_CONTENT_AS", self._commit(found.same_content[commit.sha], commit.subject))
            elif commit.sha in self.snapshot.pull_for_commit:
                self._edge(node, "MERGED_THROUGH", pull_ids[self.snapshot.pull_for_commit[commit.sha]])

        for change in self.snapshot.design_changes:
            if change.commit is not None:
                self._commit(change.commit.sha, change.commit.subject)
        for sha, number in self.snapshot.design_pull_for_commit.items():
            self._edge(f"commit_{sha}", "MERGED_THROUGH", pull_ids[number])

        vulnerabilities = self.snapshot.vulnerabilities
        updates = {} if vulnerabilities is None else {update.number: update for update in vulnerabilities.updates}
        for pull in pulls:
            update = updates.get(pull.number)
            updated: dict = {}
            if update is not None:
                updated = {"update_by": update.bot, "update_kinds": list(update.kinds)}
                if update.incomplete:
                    updated["update_files_incomplete"] = True
            node = self._node(
                pull_ids[pull.number],
                "PullRequest",
                f"pull/{pull.number}",
                {
                    "number": pull.number,
                    "author": pull.author,
                    "author_is_bot": pull.author_is_bot,
                    "merged_at": _iso(pull.merged_at),
                    "merged_by": pull.merged_by,
                    "head_sha": pull.head_sha,
                    "commit_authors": list(pull.commit_authors),
                    "merge_authors": list(pull.merge_authors),
                    "has_unknown_author": pull.has_unknown_author,
                    **updated,
                },
            )
            for review in pull.reviews:
                attributes = {
                    "reviewer": review.reviewer,
                    "is_bot": review.is_bot,
                    "can_push": review.can_push,
                    "state": review.state,
                    "submitted_at": _iso(review.submitted_at),
                    "commit_sha": review.commit_sha,
                }
                page = f"pull/{pull.number}#pullrequestreview-{review.id}"
                self._edge(node, "REVIEWED_BY", self._node(f"review_{review.id}", "Review", page, attributes))
            self._checks(node, pull.checks, pull.head_sha)
        self._checks(target, self.snapshot.release_checks, found.release.commit_sha)
        self._lookups(target, found.release.commit_sha)
        if self.snapshot.files is not None:
            self._files(target, self.snapshot.files)
        if self.snapshot.settings is not None:
            self._settings(target, self.snapshot.settings)
        if vulnerabilities is not None:
            self._vulnerabilities(target, vulnerabilities)
        if self.snapshot.comparisons is not None:
            self._comparisons(target, self.snapshot.comparisons)
        if self.snapshot.tools is not None:
            self._tool_runs(target, self.snapshot.tools.found, scheduled=False)
            self._tool_runs(target, self.snapshot.tools.scheduled, scheduled=True)

        return EvidenceGraph(
            graph_id=f"scan_{self.observed_at.isoformat()}_{uuid.uuid4().hex[:6]}",
            created_at=self.observed_at,
            nodes=tuple(self.nodes.values()),
            edges=tuple(self.edges),
            adapter_manifest=(AdapterInvocation(adapter=ADAPTER_NAME, version=ADAPTER_VERSION),),
        )

    def _node(self, node_id: str, node_type: str, page: str, attributes: dict, repo: str | None = None) -> str:
        """`page` is a page of `repo`, or a whole address."""
        repo = repo or self.snapshot.repo
        url = page if page.startswith("https://") else f"https://github.com/{repo}/{page}"
        self.nodes.setdefault(
            node_id,
            EvidenceNode(
                id=node_id,
                type=node_type,
                observed_at=self.observed_at,
                source={"repo": repo, "url": url},
                evidence_level=EVIDENCE_LEVEL,
                attributes=attributes,
            ),
        )
        return node_id

    def _edge(self, source_id: str, edge_type: str, target_id: str) -> None:
        self.edges.append(
            EvidenceEdge(source_id=source_id, target_id=target_id, type=edge_type, observed_at=self.observed_at)
        )

    def _release(self, release: ReleaseInfo, *, is_target: bool) -> str:
        tag = _shown_tag(release.tag)
        attributes = {
            "repo": self.snapshot.repo,
            "tag": tag,
            "published_at": _iso(release.published_at),
            "commit_sha": release.commit_sha,
            "is_target": is_target,
        }
        if is_target:
            attributes["compare_status"] = self.snapshot.range.status
            if self.extended:
                attributes["immutable"] = release.immutable
        kind = "tree" if release.published_at is None else "releases/tag"
        return self._node(f"release_{tag}", "Release", f"{kind}/{quote(release.tag)}", attributes)

    def _commit(self, sha: str, subject: str) -> str:
        return self._node(f"commit_{sha}", "Commit", f"commit/{sha}", {"sha": sha, "subject": clean_text(subject)})

    def _lookups(self, release_id: str, sha: str) -> None:
        lookups = [{"place": place, "result": "looked"} for place in ("changes", "reviews", "checks")]
        if self.extended:
            lookups.append(self._security_tools())
        for attributes in lookups:
            self._looked_at(release_id, f"commits/{sha}", attributes)
        if self.extended:
            self._looked_at(release_id, "actions", self._scheduled_tools())

    def _looked_at(self, release_id: str, page: str, attributes: dict, repo: str | None = None) -> None:
        node = self._node(f"lookup_{attributes['place']}", "Lookup", page, attributes, repo)
        self._edge(release_id, "LOOKED_AT", node)

    def _security_tools(self) -> dict:
        tools = self.snapshot.tools
        unread = tools.unread_workflows or tools.unread_runs or not tools.all_runs_listed
        is_whole = self.snapshot.files.complete and not unread
        permission = tools.runs.missing_permission
        return {
            "place": "security-tools",
            "result": "not-allowed" if not tools.runs.allowed else "looked" if is_whole else "incomplete",
            "runs": tools.runs.answer,
            "named": [
                {
                    "tool": named.tool,
                    "kind": named.kind,
                    "workflow": clean_text(named.workflow),
                    "run_listed": named.run_listed,
                    "callable": named.callable,
                }
                for named in tools.named
            ],
            "unread_workflows": tools.unread_workflows,
            "unread_runs": tools.unread_runs,
            "default_setup_listed": tools.default_setup_listed,
            "list_version": LIST_VERSION,
            "older_than_90_days": self.observed_at - self.snapshot.range.release.published_at > _RUNS_MAY_BE_DELETED,
            **({} if permission is None else {"missing_permission": permission}),
        }

    def _scheduled_tools(self) -> dict:
        tools = self.snapshot.tools
        unread = tools.unread_workflows or tools.scheduled_unread or not self.snapshot.files.complete
        permission = tools.scheduled_permission
        return {
            "place": "scheduled-tools",
            "result": "not-allowed" if tools.scheduled_refused else "incomplete" if unread else "looked",
            "schedules": [
                {
                    "tool": schedule.tool,
                    "kind": schedule.kind,
                    "workflow": clean_text(schedule.workflow),
                    "run_listed": schedule.run_listed,
                }
                for schedule in tools.schedules
            ],
            "called": [
                {
                    "tool": called.tool,
                    "kind": called.kind,
                    "workflow": clean_text(called.workflow),
                    "called_by": clean_text(called.called_by),
                }
                for called in tools.called
            ],
            "as_of": "scan",
            **({} if permission is None else {"missing_permission": permission}),
        }

    def _tool_runs(self, release_id: str, found: tuple[ToolRun, ...], *, scheduled: bool) -> None:
        # One run can be on the released commit and also be the newest scheduled one, so the ids differ.
        prefix, edge = ("scheduledtoolrun", "HAS_SCHEDULED_TOOL_RUN") if scheduled else ("toolrun", "HAS_TOOL_RUN")
        numbers: Counter[int] = Counter()
        for run in found:
            numbers[run.job_id] += 1
            page = f"actions/runs/{run.run_id}/job/{run.job_id}"
            node = self._node(f"{prefix}_{run.job_id}_{numbers[run.job_id]}", "ToolRun", page, {
                "tool": run.tool,
                "kind": run.kind,
                "workflow": clean_text(run.workflow),
                "job": clean_text(run.job),
                "job_id": run.job_id,
                "run_id": run.run_id,
                "result": run.result,
                "event": clean_text(run.event),
                "branch": None if run.branch is None else clean_text(run.branch),
                "commit_sha": run.commit_sha,
                "run_started_at": _iso(run.run_started_at),
                "started_at": _iso(run.started_at),
                "scheduled": scheduled,
                "as_of": "scan" if scheduled else "release",
            })
            self._edge(release_id, edge, node)

    def _release_files_as_of(self) -> str:
        return "release" if self.snapshot.range.release.immutable is True else "scan"

    def _files(self, release_id: str, files: FilesRead) -> None:
        release = self.snapshot.range.release
        release_page = f"releases/tag/{quote(release.tag)}"
        release_files_as_of = self._release_files_as_of()
        owner = self.snapshot.repo.split("/")[0]
        owner_repo = f"{owner}/.github"

        def looked_at(place: str, page: str, attributes: dict, repo: str | None = None) -> None:
            self._looked_at(release_id, page, {"place": place, **attributes}, repo)

        looked_at("files", f"tree/{release.commit_sha}", {
            "result": "looked" if files.complete else "incomplete",
            "has_c_files": files.has_c_files,
            "unread_documents": files.unread_documents,
            "unread_places": [clean_text(path) for path in files.unread_places],
            "test_folders": list(files.test_folders),
            "test_folders_not_followed": list(files.test_folders_not_followed),
        })
        looked_at("release-files", release_page, {
            "result": "looked", "count": len(files.release_files), "as_of": release_files_as_of})
        if files.owner_policy is not None:
            # Without a file from it, the repository may not exist, and a link to it would lead nowhere.
            shown = owner_repo if any(file.source == "owner" for file in files.found) else owner
            page = f"https://github.com/{shown}"
            looked_at("owner-security-policy", page, {"result": files.owner_policy, "as_of": "scan"}, owner_repo)

        changes = {change.path: change for change in self.snapshot.design_changes}
        numbers: Counter[str] = Counter()
        for file in files.found:
            numbers[file.kind] += 1
            repo, page, as_of = {
                "repository": (None, _file_page(file.path, release.commit_sha), "release"),
                "release": (None, release_page, release_files_as_of),
                "owner": (owner_repo, _file_page(file.path, "HEAD"), "scan"),
            }[file.source]
            attributes = _file_attributes(file, as_of)
            changed_in = None
            if file.is_read_threat_model:
                change = changes.get(file.path)
                changed_in = None if change is None else change.commit
                if change is None:
                    attributes["changes_looked_at"] = 0
                elif changed_in is None and change.looked_at == MAX_CHANGES:
                    attributes["changes_looked_at"] = MAX_CHANGES
            node = self._node(f"file_{file.kind}_{numbers[file.kind]}", "File", page, attributes, repo)
            self._edge(release_id, "HAS_FILE", node)
            if changed_in is not None:
                self._edge(node, "TEXT_LAST_CHANGED_IN", f"commit_{changed_in.sha}")

    def _settings(self, release_id: str, settings: SettingsRead) -> None:
        release = self.snapshot.range.release
        rules, tag_rules = settings.rules, settings.tag_rules

        def looked_at(place: str, page: str, result: str, attributes: dict) -> None:
            self._looked_at(release_id, page, {"place": place, "result": result, **attributes})

        branch_result = "not-allowed" if not rules.complete else "unclear" if rules.unclear else "looked"
        looked_at("branch-rules", "rules", branch_result, {
            "branch": clean_text(settings.branch),
            "approvals": rules.approvals,
            "approval_in_some_cases": rules.approval_in_some_cases,
            "code_owners": rules.code_owners,
            "pull_request": rules.pull_request,
            "blocks_force_push": rules.blocks_force_push,
            "blocks_deletion": rules.blocks_deletion,
            "as_of": "scan",
        })
        all_shown = rules.complete and not rules.checks_hidden
        checks_result = "not-allowed" if not all_shown else "unclear" if rules.checks_unclear else "looked"
        cleaned = Counter(clean_text(name) for name in rules.required_checks)
        looks_equal = {name for name, count in cleaned.items() if count > 1}  # one name in the graph, but two checks
        looked_at("required-checks", "rules", checks_result, {
            "branch": clean_text(settings.branch),
            "checks": sorted(cleaned),
            "other_jobs": sorted(looks_equal | {clean_text(name) for name in self.snapshot.tools.other_jobs}),
            "code_scanning_tools": sorted({clean_text(tool) for tool in rules.code_scanning_tools}),
            "as_of": "scan",
        })
        tag_result = "not-allowed" if not settings.tag_rules_shown else "unclear" if tag_rules is None else "looked"
        looked_at("tag-rules", "rules", tag_result, {
            **({} if tag_rules is None else {"types": list(tag_rules)}), "as_of": "scan"})

        kinds = Counter(kind for kind, _ in settings.signatures)
        signers = Counter(clean_text(login) for kind, login in settings.signatures if kind == "person" and login)
        looked_at("signatures", f"commits/{release.commit_sha}", "looked", {
            "commits": len(settings.signatures),
            "by_person": kinds["person"],
            "by_github": kinds["github"],
            "unsigned": kinds["none"],
            "unverified": kinds["unverified"],
            "unchecked": kinds["unchecked"],
            "signers": [list(each) for each in sorted(signers.items(), key=lambda each: (-each[1], each[0]))],
            "tag_signature": release.tag_signature,
        })

        environments, reporting = settings.environments, settings.private_reporting
        found: dict = {}
        if environments.allowed:
            protected = [
                [clean_text(name), [clean_text(kind) for kind in types]]
                for name, types in environments.answer
                if types
            ]
            unclear = sum(types is None for _, types in environments.answer)
            found = {"count": len(environments.answer), "protected": protected, "unclear": unclear}
        elif environments.missing_permission is not None:
            found = {"missing_permission": environments.missing_permission}
        looked_at("environments", "deployments", "looked" if environments.allowed else "not-allowed", {
            **found, "as_of": "scan"})
        looked_at("private-reporting", "security", "looked" if reporting.allowed else "not-allowed", {
            **({"enabled": reporting.answer} if reporting.allowed else {}), "as_of": "scan"})

        attested = settings.attestations
        if attested.asked or not attested.files:
            result = "looked"
        elif any(file.digest is not None for file in self.snapshot.files.release_files):
            result = "not-allowed"
        else:
            result = "did-not-look"
        permission = attested.missing_permission
        looked_at("attestations", "attestations", result, {
            "files": attested.files,
            "asked": attested.asked,
            "refused": attested.refused,
            "listed": attested.listed,
            "types": [list(each) for each in attested.types],
            **({} if permission is None else {"missing_permission": permission}),
            "as_of": "scan",  # also for an immutable release, whose files can still get attestations
        })

    def _vulnerabilities(self, release_id: str, found: VulnerabilitiesRead) -> None:
        release, advisories, alerts = self.snapshot.range.release, found.advisories, found.alerts

        def looked_at(place: str, page: str, allowed: bool, attributes: dict) -> None:
            result = "looked" if allowed else "not-allowed"
            self._looked_at(release_id, page, {"place": place, "result": result, **attributes})

        looked_at("advisories", "security/advisories", advisories is not None, {
            **({} if advisories is None else {"count": len(advisories)}), "as_of": "scan"})
        for advisory in advisories or ():
            ghsa_id = advisory.ghsa_id  # its form was checked when it was read
            node = self._node(f"advisory_{ghsa_id}", "Advisory", f"security/advisories/{ghsa_id}", {
                "ghsa_id": ghsa_id,
                "severity": None if advisory.severity is None else clean_text(advisory.severity),
                "published_at": _iso(advisory.published_at),
                "fixed_versions": [clean_text(version) for version in advisory.fixed_versions],
                # The tag of this release is written as in its node, so that the two can be compared.
                "released": [
                    _shown_tag(tag) if tag == release.tag else clean_text(tag) for tag in advisory.released
                ],
                "database": advisory.database,
                "as_of": "scan",
            })
            self._edge(release_id, "HAS_ADVISORY", node)

        handled: dict = {}
        if alerts.allowed:
            handled = {
                "fixed": alerts.fixed,
                "dismissed": alerts.dismissed,
                "last": _iso(alerts.last),
                "last_fixed": _iso(alerts.last_fixed),
            }
        elif alerts.missing_permission is not None:
            handled = {"optional_permission": alerts.missing_permission}
        looked_at("alerts", "security/dependabot", alerts.allowed, {**handled, "as_of": "scan"})
        looked_at("updates", f"commits/{release.commit_sha}", True, {})

    def _comparisons(self, release_id: str, found: Comparisons) -> None:
        release = self.snapshot.range.release
        policy, checksums, standard, decisions = found.policy, found.checksums, found.coding_standard, found.decisions
        tree = f"tree/{release.commit_sha}"

        def looked_at(place: str, page: str, result: str, attributes: dict, repo: str | None = None) -> None:
            self._looked_at(release_id, page, {"place": place, "result": result, **attributes}, repo)

        def pairs(values: tuple[tuple[Any, str], ...]) -> list[list]:
            return [[value, clean_text(path)] for value, path in values]

        page = tree
        if policy.path is not None:
            page = _file_page(policy.path, release.commit_sha if policy.repo == self.snapshot.repo else "HEAD")
        looked_at("policy-comparison", page, policy.result, {
            "policies": policy.policies,
            "says": policy.says,
            "path": None if policy.path is None else clean_text(policy.path),
            "repo": policy.repo,
            **({"as_of": "scan"} if policy.owner_asked and policy.result == "looked" else {}),
        }, policy.repo)
        looked_at("checksum-comparison", f"releases/tag/{quote(release.tag)}", checksums.result, {
            "files": checksums.files,
            "read": checksums.read,
            "agree": checksums.agree,
            "differ": [clean_text(name) for name in checksums.differ],
            "unknown": checksums.unknown,
            "release_files": len(self.snapshot.files.release_files),
            "as_of": self._release_files_as_of(),
        })
        sboms = found.sboms
        looked_at("sbom-comparison", f"releases/tag/{quote(release.tag)}", sboms.result, {
            **_sbom_attributes(sboms),
            **({} if sboms.result == "did-not-look" else {"as_of": self._release_files_as_of()}),
        })
        owners = found.code_owners
        page = tree if owners.path is None else _file_page(owners.path, release.commit_sha)
        looked_at("code-owner-comparison", page, owners.result, {
            "path": owners.path,  # one of three fixed names
            "pulls": [
                {
                    "number": pull.number,
                    "files_shown": pull.files_shown,
                    "complete": pull.complete,
                    "groups": [{**asdict(group), "reviewers": list(group.reviewers)} for group in pull.groups],
                }
                for pull in owners.pulls
            ],
        })
        looked_at("coding-standard-comparison", tree, standard.result, {
            "standards": standard.standards, "tools": pairs(standard.tools)})
        looked_at("decision-comparison", tree, decisions.result, {
            "records": decisions.records,
            "linked": decisions.linked,
            "merged": pairs(decisions.merged),
            "not_merged": pairs(decisions.not_merged),
            "only_record": pairs(decisions.only_record),
            "not_shown": decisions.not_shown,
        })
        sites = found.package_sites
        looked_at("package-sites", tree, sites.result, {
            "files": list(sites.files),  # of two fixed names
            "unread_files": list(sites.unread_files),
            "packages": [_package_attributes(each) for each in sites.packages],
            **({"as_of": "scan"} if sites.packages else {}),
        })

    def _checks(self, owner_id: str, checks: tuple[CheckInfo, ...], sha: str) -> None:
        for check in checks:
            page = f"commit/{sha}/checks" if check.group == "status" else f"runs/{check.id}"
            attributes = {
                "group": check.group,
                "name": clean_text(check.name),
                "conclusion": check.conclusion,
                "started_at": _iso(check.started_at),
                "completed_at": _iso(check.completed_at),
            }
            self._edge(owner_id, "CHECKED_BY", self._node(f"check_{check.id}", "Check", page, attributes))
