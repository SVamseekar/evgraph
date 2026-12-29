"""Rules about known security tools: which ran on the released commit, which on a schedule, and which the rules of
the branch or the workflow files name. One more rule is about test folders.

A rule speaks only when the adapter recorded its lookup. A tool outside the adapter's list is not recognized, so
no rule says that nothing ran. "Ran and finished" says nothing about what a tool found.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from evgraph_core import EvidenceGraph, EvidenceLevel, EvidenceNode, EvidenceStrength, Finding, Reason

from evgraph_rules._release_graph import (
    MAX_LISTED,
    PARTIAL_LISTING,
    REASONING_CLASS,
    Answer,
    ReleaseGraph,
    did_not_look,
    finding,
    left_open,
    listed,
    met,
    not_followed,
    not_shown,
    not_there,
    parse_time,
)
from evgraph_rules.release_checks import run_key, run_number, without_copies
from evgraph_rules.release_settings import rules_not_all_shown

CODE_ANALYSIS = "code-analysis"
DEPENDENCY_SCANNING = "dependency-scanning"
SECURITY_TESTING = "security-testing"
ALL_KINDS = frozenset({CODE_ANALYSIS, DEPENDENCY_SCANNING, SECURITY_TESTING})

_THE_COMMIT = "the released commit"
_REMOVES_OLD = "GitHub removes old runs after some time"
_CUT = "GitHub sent only part of the list of files or of workflow runs"
_NONE_TODAY = "Today, evgraph did not recognize a scheduled run of a known security tool"
# Evgraph asks only for the runs of files at the release. It would not see a schedule that was added later.
_NO_SCHEDULE = (
    "Evgraph did not recognize a known security tool in a workflow file at the release that has a schedule"
)
_DEFAULT_SETUP = "dynamic/"  # the start of the "workflow" of a run of CodeQL's default setup, which has no file
# The conclusions of a check that show that it ran. One that was cancelled may not have started.
_RAN = frozenset({"success", "failure", "neutral", "timed_out"})

# An answer, and the nodes that it rests on besides the release.
Cited = tuple[Answer, list[EvidenceNode]]


def _may_be_deleted(statement: str) -> Answer:
    return *left_open(statement)[:2], Reason.MAY_BE_DELETED


# --- words ---


def _tools(found: list[dict]) -> list[str]:
    """The names of the tools, each once."""
    return list(dict.fromkeys(each["tool"] for each in found))


def _file(found: dict) -> str:
    return found["workflow"].rpartition("/")[2]


def _files(entries: list[dict]) -> list[str]:
    return list(dict.fromkeys(_file(entry) for entry in entries))


def _capital(text: str) -> str:
    """For a sentence that starts with a word of ours. The name of a tool keeps its own case."""
    return text[0].upper() + text[1:]


def _count(number: int, thing: str) -> str:
    return f"{number} {thing}{'' if number == 1 else 's'}"


def _which_step(runs: list[dict]) -> str:
    """What failed or finished. In the default setup of CodeQL, evgraph knows the result of the job only."""
    in_setup = [run for run in runs if run["workflow"].startswith(_DEFAULT_SETUP)]
    in_files = _tools([run for run in runs if not run["workflow"].startswith(_DEFAULT_SETUP)])
    parts = []
    if in_files:
        parts.append(f"{'a step that names' if len(in_files) == 1 else 'steps that name'} {listed(in_files)}")
    if in_setup:
        parts.append(f"a job of {listed(_tools(in_setup))}'s default setup")
    return " and ".join(parts)


def _step_or_job(tools: list[str]) -> str:
    return f"The {'step or job' if len(tools) == 1 else 'steps or jobs'} of {listed(tools)}"


def _naming(entries: list[dict], files: str = "Workflow files") -> str:
    """Which files name which tools. With several files, each tool is followed by its own."""
    if len(_files(entries)) == 1:
        return f"{_file(entries[0])} names {listed(_tools(entries))}"
    each = [f"{tool} ({listed(_files([e for e in entries if e['tool'] == tool]))})" for tool in _tools(entries)]
    return f"{files} name {listed(each)}"


# --- what became of the runs, if none settles the question ---


def _at_the_release(runs: list[dict]) -> tuple[str, str]:
    """Where the runs were, and the start of a sentence about what their workflows name."""
    if len({run["workflow"] for run in runs}) == 1:
        return f"a workflow for {_THE_COMMIT}", f"A workflow for {_THE_COMMIT} names"
    return f"workflows for {_THE_COMMIT}", f"Workflows for {_THE_COMMIT} name"


def _on_a_schedule(runs: list[dict]) -> tuple[str, str]:
    if len({run["run_id"] for run in runs}) > 1:
        return "scheduled runs", "The workflows of scheduled runs name"
    where = "a scheduled run" + _that_started(runs)
    return where, f"The workflow of {where} names"


def _that_started(runs: list[dict]) -> str:
    """The start of the one run that these belong to. A job of it can have started on a later day."""
    started = next((run["run_started_at"] for run in runs if run["run_started_at"]), None)
    return f" that started on {started[:10]}" if started else ""


def _unsettled(runs: list[dict], result: str, place: Callable[[list[dict]], tuple[str, str]]) -> Answer:
    """What to say about runs that all have this result, which is not "finished"."""
    tools = _tools(runs)
    is_one = len(tools) == 1
    where, workflows_name = place(runs)
    the_tool = "the tool" if is_one else "the tools"
    if result == "failed":
        return left_open(
            f"{_capital(_which_step(runs))} failed in {where}; evgraph cannot tell whether {the_tool} found a problem "
            "or something else went wrong"
        )
    if result == "running":
        return left_open(f"{_step_or_job(tools)} had not finished in {where}")
    if result == "other-code":
        subject = _which_step(runs)
        they = "it" if is_one and " and " not in subject else "they"
        return left_open(f"{_capital(subject)} finished in {where}, but {they} may have checked other code")
    if result == "not-run":
        return left_open(f"{_step_or_job(tools)} {'was' if is_one else 'were'} skipped or cancelled in {where}")
    if result == "steps-deleted":
        jobs = "job" if len({run["job_id"] for run in runs}) == 1 else "jobs"
        return _may_be_deleted(
            f"{workflows_name} {listed(tools)}, but GitHub shows no steps of {'its' if is_one else 'their'} {jobs}"
        )
    return left_open(
        f"{workflows_name} {listed(tools)}, but evgraph could not tell whether {the_tool} ran and finished"
    )


# The first result that a run has gives the answer.
_UNSETTLED = ("failed", "running", "steps-deleted", "other-code", "unclear", "not-run")


def _attributes(nodes: list[EvidenceNode]) -> list[dict]:
    return [node.attributes for node in nodes]


def _with_result(runs: list[EvidenceNode], *results: str) -> list[EvidenceNode]:
    return [run for run in runs if run.attributes["result"] in results]


def _first_unsettled(
    runs: list[EvidenceNode], lookup: EvidenceNode, place: Callable[[list[dict]], tuple[str, str]]
) -> Cited | None:
    for result in _UNSETTLED:
        if of_result := _with_result(runs, result):
            answer = _unsettled(_attributes(of_result), result, place)
            return answer, [*of_result, lookup] if answer[2] else of_result
    return None


# --- the released commit ---


def answer_on_release(
    release: ReleaseGraph, lookup: EvidenceNode, is_wanted: Callable[[dict], bool], what: str
) -> Cited:
    """Whether a wanted tool ran on the released commit. `lookup` is that of "security-tools".

    `is_wanted` gets the attributes of a ToolRun or an entry of "named"; both have "tool" and "kind". `what` names
    the wanted tools where evgraph recognized none, such as "a code analysis tool" or "CodeQL".
    """
    runs = [run for run in release.linked(release.target.id, "HAS_TOOL_RUN") if is_wanted(run.attributes)]
    if finished := _with_result(runs, "finished"):
        failed = _with_result(runs, "failed")
        published_at = release.target.attributes["published_at"]
        return met(_finished(_attributes(finished), _attributes(failed), published_at)), [*finished, *failed]
    if unsettled := _first_unsettled(runs, lookup, _at_the_release):
        return unsettled
    named = [entry for entry in lookup.attributes["named"] if is_wanted(entry)]
    checks = release.linked(release.target.id, "CHECKED_BY")
    return _not_recognized(lookup.attributes, named, checks, what), [lookup]


def _finished(finished: list[dict], failed: list[dict], published_at: str) -> str:
    statement = f"{listed(_tools(finished))} ran and finished on {_THE_COMMIT}"
    published = parse_time(published_at)
    starts = [parse_time(run["started_at"]) for run in finished]
    if all(start is not None and start > published for start in starts):
        statement += ", after the release was published"
    if failed:
        where = _at_the_release(failed)[0].replace(_THE_COMMIT, "this commit")
        statement += f"; {_which_step(failed)} failed in {where}"
    return statement


def _not_recognized(found: dict, named: list[dict], checks: list[EvidenceNode], what: str) -> Answer:
    """The answer without a run of a wanted tool. `named` are the workflow files that name one."""
    if found["result"] == "not-allowed":
        return not_shown(f"GitHub did not show evgraph the workflow runs of {_THE_COMMIT}")
    if not found["runs"] and found["older_than_90_days"]:
        return _may_be_deleted(f"GitHub lists no workflow run for {_THE_COMMIT}; it removes old ones after some time")
    none = f"Evgraph did not recognize {what} in the workflow runs of {_THE_COMMIT}"
    if found["result"] == "incomplete":
        return left_open(f"{none}, but {_not_read(found)}")
    if named:
        return _only_named(found, named, none)
    statement = none + _other_checks(checks)
    if found["older_than_90_days"]:  # some runs are left, but the list may no longer be complete
        return _may_be_deleted(f"{statement}. {_REMOVES_OLD}")
    return not_there(statement)


def _not_read(found: dict) -> str:
    parts = [("unread_workflows", "workflow file"), ("unread_runs", "workflow run")]
    unread = [_count(found[key], thing) for key, thing in parts if found[key]]
    return f"it did not read {listed(unread)}" if unread else _CUT


def _only_named(found: dict, named: list[dict], none: str) -> Answer:
    """A file names a wanted tool, but no job of the released commit does. What can hide a run is said first."""

    def words(entries: list[dict]) -> tuple[str, str, str]:
        is_one = len(_files(entries)) == 1
        the_tool = "the tool" if len(_tools(entries)) == 1 else "the tools"
        return "it" if is_one else "these files", "this file" if is_one else "these files", the_tool

    if with_run := [entry for entry in named if entry["run_listed"]]:
        it, _, the_tool = words(with_run)
        runs, jobs = ("a run", "its jobs") if it == "it" else ("runs", "their jobs")
        return left_open(
            f"{_naming(with_run)}, and GitHub lists {runs} of {it} for {_THE_COMMIT}, "
            f"but evgraph did not recognize {the_tool} in {jobs}"
        )
    if found["older_than_90_days"]:
        it, _, _ = words(named)
        return _may_be_deleted(
            f"{_naming(named)}, and GitHub lists no run of {it} for {_THE_COMMIT}. {_REMOVES_OLD}"
        )
    if from_others := [entry for entry in named if entry["callable"]]:
        it, this_file, the_tool = words(from_others)
        return left_open(
            f"{_naming(from_others)}, and GitHub lists no run of {it} for {_THE_COMMIT}. "
            f"Other workflows can call {this_file}, so evgraph could not tell whether {the_tool} ran"
        )
    it, _, _ = words(named)
    return not_there(f"{none}. {_naming(named)}, but GitHub lists no run of {it} for this commit")


def _other_checks(checks: list[EvidenceNode]) -> str:
    """How many checks ran, and the names of the first ones."""
    names = [check.attributes["name"] for check in without_copies(checks) if check.attributes["conclusion"] in _RAN]
    if not names:
        return ""
    first = list(dict.fromkeys(names))[:MAX_LISTED]
    before = ":" if len(first) == len(names) else ", for example"
    return f". {_count(len(names), 'other check')} ran{before} {listed(first)}"


class _ToolRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation.

    The base of the rules about security tools. They are silent without their lookup.
    """

    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM
    id: str
    place = "security-tools"
    second_place: str | None = None  # another lookup without which the rule is silent

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        lookup = release.lookup(self.place)
        if lookup is None or (self.second_place is not None and release.lookup(self.second_place) is None):
            return []
        (outcome, statement, reason), cited = self._answer(release, lookup)
        return [finding(self.id, outcome, statement, [release.target, *cited], reason, self.reasoning_class)]

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        raise NotImplementedError


class _RanOnReleaseRule(_ToolRule):
    """The base of the rules that ask for a finished run of a tool of some kinds on the released commit.

    It does not show what the tool found, or that anybody read the result.
    """

    kinds: frozenset[str]
    what: str  # a tool of these kinds, with its article

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        return answer_on_release(release, lookup, lambda found: found["kind"] in self.kinds, self.what)


class CodeAnalysisRanOnReleaseRule(_RanOnReleaseRule):
    """A known code analysis tool ran and finished on the released commit."""

    id = "code-analysis-ran-on-release"
    name = "Code analysis ran on the released commit"
    kinds = frozenset({CODE_ANALYSIS})
    what = "a code analysis tool"


class DependencyScanRanOnReleaseRule(_RanOnReleaseRule):
    """A known dependency scanner ran and finished on the released commit."""

    id = "dependency-scan-ran-on-release"
    name = "A dependency scan ran on the released commit"
    kinds = frozenset({DEPENDENCY_SCANNING})
    what = "a dependency scanner"


class SecurityTestRanOnReleaseRule(_RanOnReleaseRule):
    """A known tool for fuzzing or dynamic testing ran and finished on the released commit."""

    id = "security-test-ran-on-release"
    name = "A security test ran on the released commit"
    kinds = frozenset({SECURITY_TESTING})
    what = "a fuzzing or dynamic testing tool"


class SecurityToolRanOnReleaseRule(_RanOnReleaseRule):
    """A known security tool of any kind ran and finished on the released commit."""

    id = "security-tool-ran-on-release"
    name = "A security tool ran on the released commit"
    kinds = ALL_KINDS
    what = "a security tool"


# --- on a schedule ---


class ScheduledSecurityScanRanRule(_ToolRule):
    """A scheduled run of a known security tool finished.

    It does not show what the tool found, that the scans go on, or that they cover the released code: the runs are
    those that GitHub shows on the day of the scan.
    """

    id = "scheduled-security-scan-ran"
    name = "A scheduled security scan ran"
    place = "scheduled-tools"
    second_place = "security-tools"

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        runs = release.linked(release.target.id, "HAS_SCHEDULED_TOOL_RUN")
        if finished := _newest_of_each_tool(_with_result(runs, "finished", "other-code")):
            failed = _with_result(runs, "failed")
            statement = _finished_on_schedule(_attributes(finished))
            if failed:
                of_failed = _attributes(failed)
                statement += f"; {_which_step(of_failed)} failed in {_on_a_schedule(of_failed)[0]}"
            return met(statement), [*finished, *failed]
        return _first_unsettled(runs, lookup, _on_a_schedule) or _no_scheduled_run(release, lookup)


def _newest_of_each_tool(runs: list[EvidenceNode]) -> list[EvidenceNode]:
    """One run of each tool. One that may have checked other code counts only if the tool has no other."""

    def rank(run: EvidenceNode) -> tuple[bool, str]:
        return run.attributes["result"] == "finished", run.attributes["run_started_at"] or ""

    return [
        max((run for run in runs if run.attributes["tool"] == tool), key=rank) for tool in _tools(_attributes(runs))
    ]


def _finished_on_schedule(runs: list[dict]) -> str:
    """`runs` has one run of each tool."""
    if len({run["run_id"] for run in runs}) == 1:
        tools = _tools(runs)
        branch = f", on the branch {runs[0]['branch']}" if runs[0]["branch"] else ""
        other = _tools([run for run in runs if run["result"] == "other-code"])
        which = listed(other) if other != tools else "it" if len(tools) == 1 else "they"
        may_differ = f"; {which} may have checked other code" if other else ""
        return f"A scheduled run of {listed(tools)}{_that_started(runs)} finished{branch}{may_differ}"
    each = []
    for run in runs:
        details = [f"started on {run['run_started_at'][:10]}"] if run["run_started_at"] else []
        details += [f"branch {run['branch']}"] if run["branch"] else []
        details += ["may have checked other code"] if run["result"] == "other-code" else []
        each.append(run["tool"] + (f" ({', '.join(details)})" if details else ""))
    return f"Scheduled runs of {listed(each)} finished"


def _no_scheduled_run(release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
    """The files are those of the release, but the scheduled runs are those of today.

    A report calls everything of today if the lookup of the scheduled runs is cited. So an answer about both says
    itself what is of which time, and cites only the lookup that holds the files of the release.
    """
    found = lookup.attributes
    if answer := _open_or_seen_today(found):
        return answer, [lookup]
    at_the_release = release.lookup("security-tools")
    if found["result"] == "incomplete":
        unseen = "but it may not have seen all workflow files and scheduled runs"
        return left_open(f"{_NONE_TODAY}, {unseen}"), [at_the_release]
    if called := found["called"]:
        return left_open(_can_start(called)), [at_the_release]
    if at_the_release.attributes["default_setup_listed"]:
        runs = release.linked(release.target.id, "HAS_TOOL_RUN")
        in_setup = [run for run in runs if run.attributes["workflow"].startswith(_DEFAULT_SETUP)]
        return left_open(
            f"GitHub lists a run of CodeQL's default setup for {_THE_COMMIT}. It does not mark scheduled runs of this "
            "setup, so evgraph could not tell whether there are any"
        ), in_setup or [at_the_release]
    schedules = found["schedules"]
    seen = _without_a_run(schedules) if schedules else _NO_SCHEDULE
    if answer := _default_setup_may_have_run(seen, at_the_release.attributes):
        return answer, [at_the_release]
    return not_there(seen), [at_the_release]


def _default_setup_may_have_run(seen: str, on_commit: dict) -> Answer | None:
    """The answer if evgraph cannot know whether CodeQL's default setup ran on the released commit."""
    unknown = "so evgraph could not tell whether CodeQL's default setup ran, which can have a schedule too"
    if on_commit["result"] == "not-allowed":
        return not_shown(f"{seen}. GitHub did not show evgraph the workflow runs of {_THE_COMMIT}, {unknown}")
    if on_commit["default_setup_listed"] is None:
        return left_open(f"{seen}. GitHub lists only part of the workflow runs of {_THE_COMMIT}, {unknown}")
    if on_commit["older_than_90_days"]:
        return _may_be_deleted(f"{seen}. {_REMOVES_OLD}, {unknown}")
    return None


def _without_a_run(schedules: list[dict]) -> str:
    # Only completed runs are asked for, so one that is still going on may exist.
    if len(_files(schedules)) == 1:
        has, it = f"{_file(schedules[0])} has a schedule and names {listed(_tools(schedules))}", "it"
    else:
        has, it = _naming(schedules, "workflow files with a schedule"), "these files"
    return f"At the release, {has}; today GitHub lists no completed scheduled run of {it}"


def _can_start(called: list[dict]) -> str:
    """The files with a schedule that can start others with a known tool."""
    callers = list(dict.fromkeys(entry["called_by"].rpartition("/")[2] for entry in called))
    if len(_files(called)) == 1:
        started = f"{_file(called[0])}, which names {listed(_tools(called))}"
    else:
        started = _naming(called, "workflow files that")
    return (
        f"At the release, {listed(callers)} {'has' if len(callers) == 1 else 'have'} a schedule and can start "
        f"{started}; evgraph did not look at the scheduled runs of {listed(callers)}"
    )


def _open_or_seen_today(found: dict) -> Answer | None:
    """The answer if GitHub did not show something, or if it lists a scheduled run without a recognized tool."""
    schedules = found["schedules"]
    if refused := [entry for entry in schedules if entry["run_listed"] is None]:
        return not_shown(f"GitHub did not show evgraph the scheduled runs of {listed(_files(refused))}")
    if found["result"] == "not-allowed":
        return not_shown("GitHub did not show evgraph all scheduled workflow runs and their jobs")
    if found["result"] == "incomplete":
        return None
    if with_run := _files([entry for entry in schedules if entry["run_listed"]]):
        runs, them = ("a scheduled run", "it") if len(with_run) == 1 else ("scheduled runs", "them")
        return left_open(
            f"GitHub lists {runs} of {listed(with_run)}, but evgraph did not recognize a known security tool in {them}"
        )
    return None


# --- required by the rules of the branch ---

# The names in a code scanning rule that evgraph knows, with the kind of the tool.
_CODE_SCANNING = {"CodeQL": CODE_ANALYSIS}
_NO_NAME = "without a readable name"
# The results of a job that show which tools it is for. With the others, evgraph could not tell what the job did, or
# the run was for other code.
_IDENTIFYING = ("finished", "failed", "running", "not-run")
# These jobs name the tool too. They identify no check, but they do not speak against the other jobs of their name.
_NAMING_THE_TOOL = (*_IDENTIFYING, "other-code", "steps-deleted")


@dataclass(frozen=True)
class _RequiredCheck:
    """A check that a rule requires, with the recorded tools of the jobs of its name."""

    name: str
    runs: list[EvidenceNode]  # those that show which tools it is for; empty if evgraph could not tell
    unsure: list[EvidenceNode]  # the others

    def of_kinds(self, kinds: frozenset[str]) -> list[EvidenceNode]:
        return [run for run in self.runs if run.attributes["kind"] in kinds]

    def may_run(self, kinds: frozenset[str]) -> bool:
        """Whether evgraph could not tell if it runs a tool of these kinds. For a check without a known one."""
        return not self.runs or any(run.attributes["kind"] in kinds for run in self.unsure)


def _by(nodes: list[EvidenceNode], attribute: str) -> dict[str, list[EvidenceNode]]:
    found: dict[str, list[EvidenceNode]] = {}
    for node in nodes:
        found.setdefault(node.attributes[attribute], []).append(node)
    return found


def _required_checks(release: ReleaseGraph, lookup: dict) -> list[_RequiredCheck]:
    """Each required check once. A name that a job without a known tool can have too says nothing about a tool."""
    runs = _by(release.linked(release.target.id, "HAS_TOOL_RUN"), "job")
    checks = _by(release.linked(release.target.id, "CHECKED_BY"), "name")
    shared = set(lookup["other_jobs"])
    found = []
    for name in dict.fromkeys(lookup["checks"]):
        of_name = runs.get(name, [])
        is_tool = name.strip() and name not in shared and _are_tool_jobs(checks.get(name, []), of_name)
        identifying = _with_result(of_name, *_IDENTIFYING) if is_tool else []
        ids = {run.id for run in identifying}
        found.append(_RequiredCheck(name, identifying, [run for run in of_name if run.id not in ids]))
    return found


def _are_tool_jobs(checks: list[EvidenceNode], runs: list[EvidenceNode]) -> bool:
    """Whether all these checks of one name are jobs that name a tool. GitHub gives a job and its check one id.

    When some jobs of a workflow run again, GitHub copies the others under new ids, and `runs` holds the newest copy
    only. An earlier check with other times can be the same job before a rerun or a second job of that name, and
    GitHub's record does not tell which. Jobs that were skipped can have equal times without being copies.
    """
    ids = {f"check_{run.attributes['job_id']}" for run in _with_result(runs, *_NAMING_THE_TOOL)}
    unclear = {f"check_{run.attributes['job_id']}" for run in runs} - ids
    newest_copy: dict[tuple, int] = {}
    for check in checks:
        if check.id in ids and check.attributes["completed_at"] and check.attributes["conclusion"] != "skipped":
            newest_copy[run_key(check)] = max(run_number(check), newest_copy.get(run_key(check), 0))
    return all(
        check.id in ids or (check.id not in unclear and run_number(check) < newest_copy.get(run_key(check), 0))
        for check in checks
    )


def _requires(branch: str, is_one: bool) -> str:
    """The start of a sentence about what is required. Several things can come from one rule or from several."""
    return f"A rule on the branch {branch} requires" if is_one else f"The branch {branch} requires"


def _requirement(
    branch: str, checks: list[tuple[str, list[EvidenceNode]]], results: list[str], *, only_names: bool = False
) -> str:
    """What is required: checks, each with runs that show its tools, and results of code scanning.

    The rules are those of today, but the tools of a check are known from the released commit, so each half says its
    own time. `only_names` leaves open whether a tool ran.
    """
    names = [name for name, _ in checks]
    things = [f"the {'check' if len(names) == 1 else 'checks'} {listed(names)}"] if names else []
    things += [f"results of {listed(results)}"] if results else []
    both = (", and " if len(names) > 1 else " and ").join(things)
    rule = f"{_requires(branch, len(names) + len(results) == 1)} {both}"
    if not checks:
        return rule
    return f"Today, {rule[0].lower()}{rule[1:]}; on {_THE_COMMIT}, {_what_the_jobs_did(checks, only_names)}"


def _what_the_jobs_did(checks: list[tuple[str, list[EvidenceNode]]], only_names: bool) -> str:
    """Which tools jobs of these names ran, or are only set up to run if not each of these steps finished."""
    groups: dict[tuple[bool, tuple[str, ...]], list[str]] = {}
    jobs: dict[tuple[bool, tuple[str, ...]], set[int]] = {}
    for name, nodes in checks:
        runs = _attributes(nodes)
        key = not only_names and all(run["result"] == "finished" for run in runs), tuple(_tools(runs))
        groups.setdefault(key, []).append(name)
        jobs.setdefault(key, set()).update(run["job_id"] for run in runs)
    parts = []
    for (ran, tools), names in list(groups.items())[:MAX_LISTED]:
        is_one = len(jobs[ran, tools]) == 1
        if len(groups) > 1:
            which = f"named {listed(names)}"
        else:
            which = "of that name" if len(names) == 1 else "of these names"
        verb = "ran" if ran else f"{'is' if is_one else 'are'} set up to run"
        # Not "the job": another one of that name can have another tool, or a result that identifies nothing.
        parts.append(f"{'a job' if is_one else 'jobs'} {which} {verb} {listed(list(tools))}")
    if more := sum(len(names) for names in list(groups.values())[MAX_LISTED:]):
        have = "has a job that names a known tool" if more == 1 else "have jobs that name known tools"
        parts.append(f"{_count(more, 'more check')} {have}")
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])}, and {parts[-1]}"


def _rest_on(lookup: EvidenceNode, checks: list[tuple[str, list[EvidenceNode]]]) -> list[EvidenceNode]:
    """What a sentence about requirements cites. A report calls everything of today if the rules are cited, which is
    wrong for the jobs of the released commit. With them, the sentence says itself what is of today."""
    return [run for _, runs in checks for run in runs] or [lookup]


class _RequiredByBranchRule(_ToolRule):
    """The base of the rules that ask whether the rules of the branch require a tool of some kinds.

    A check is known only by its name, so evgraph looks for jobs of that name on the released commit. Who may bypass
    a rule is not visible, and the settings are those of today.
    """

    place = "required-checks"
    kinds: frozenset[str]
    what: str  # a tool of these kinds, with its article
    question: str  # what evgraph could not tell if GitHub did not show all rules
    undecided = "whether it runs {what}"  # what evgraph could not tell about a single check

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        found = lookup.attributes
        branch, scanning = found["branch"], list(dict.fromkeys(found["code_scanning_tools"]))
        checks = _required_checks(release, found)
        if required := self._required(checks, scanning):
            return met(_requirement(branch, *required)), _rest_on(lookup, required[0])
        if found["result"] == "not-allowed":
            return rules_not_all_shown(branch, self.question), [lookup]
        open_ends = self._open_ends(branch, checks, scanning)
        if found["result"] == "unclear":
            open_ends.append(
                f"{_requires(branch, True)} checks, workflows or results of code scanning, "
                "but evgraph could not tell which"
            )
        if open_ends:
            return left_open(". ".join(open_ends)), [lookup]
        if not checks and not scanning:
            return not_there(_nothing_required(branch)), [lookup]
        others = [(check.name, check.runs) for check in checks]
        statement = f"{_requirement(branch, others, scanning)}, but no known {self.what.partition(' ')[2]}"
        return not_there(statement), _rest_on(lookup, others)

    def _required(
        self, checks: list[_RequiredCheck], scanning: list[str]
    ) -> tuple[list[tuple[str, list[EvidenceNode]]], list[str]] | None:
        """The required checks with a tool of these kinds, and such tools whose results are required."""
        of_kinds = [(check.name, runs) for check in checks if (runs := check.of_kinds(self.kinds))]
        results = [name for name in scanning if _CODE_SCANNING.get(name) in self.kinds]
        return (of_kinds, results) if of_kinds or results else None

    def _open_ends(self, branch: str, checks: list[_RequiredCheck], scanning: list[str]) -> list[str]:
        """What is required that evgraph could not judge, in sentences."""
        sentences = []
        undecided = [check.name for check in checks if check.may_run(self.kinds)]
        # Nothing may be left of a name without control characters and the like.
        readable = [name for name in undecided if name.strip()]
        if undecided and len(checks) == 1:
            sentences.append(
                f"{_requires(branch, True)} a check {f'named {readable[0]}' if readable else _NO_NAME}; "
                f"evgraph could not tell {self.undecided.format(what=self.what)}"
            )
        elif undecided:
            sentences.append(
                f"{_requires(branch, False)} {len(checks)} checks{f', for example {readable[0]}' if readable else ''}; "
                f"evgraph could not tell that one of them runs {self.what}"
            )
        unknown = [name for name in scanning if name not in _CODE_SCANNING]
        if unknown := [name if name.strip() else f"a tool {_NO_NAME}" for name in unknown]:
            is_one = len(unknown) == 1
            sentences.append(
                f"{_requires(branch, is_one)} results of {listed(unknown)}; "
                f"evgraph does not know what {'that name stands' if is_one else 'these names stand'} for"
            )
        return sentences


def _nothing_required(branch: str) -> str:
    return f"No rule on the branch {branch} requires a status check or results of code scanning"


class SecurityCheckRequiredByBranchRule(_RequiredByBranchRule):
    """A rule of the branch requires a check that runs a known security tool, or the results of one."""

    id = "security-check-required-by-branch-rule"
    name = "The branch requires a security check"
    kinds = ALL_KINDS
    what = "a security tool"
    question = "a security check is required"
    undecided = "which tool it runs"


class CodeAnalysisRequiredByBranchRule(_RequiredByBranchRule):
    """A rule of the branch requires a check that runs a known code analysis tool, or the results of one."""

    id = "code-analysis-required-by-branch-rule"
    name = "The branch requires code analysis"
    kinds = frozenset({CODE_ANALYSIS})
    what = "a code analysis tool"
    question = "code analysis is required"


class SecurityTestRequiredByBranchRule(_RequiredByBranchRule):
    """A rule of the branch requires a check that runs a known tool for fuzzing or dynamic testing."""

    id = "security-test-required-by-branch-rule"
    name = "The branch requires a security test"
    kinds = frozenset({SECURITY_TESTING})
    what = "a fuzzing or dynamic testing tool"
    question = "a security test is required"


class RequiredSecurityCheckRanOnReleaseRule(SecurityCheckRequiredByBranchRule):
    """A security tool that the rules of the branch require today ran and finished on the released commit.

    For a required check only its own jobs count, not another run of the same tool.
    """

    id = "required-security-check-ran-on-release"
    name = "A required security check ran on the released commit"
    second_place = "security-tools"

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        found = lookup.attributes
        checks, scanning = _required_checks(release, found), list(dict.fromkeys(found["code_scanning_tools"]))
        required = self._required(checks, scanning)
        if required is None:
            (outcome, statement, reason), cited = super()._answer(release, lookup)
            if reason is Reason.NOT_THERE:
                statement += ", so there are no results to look for"
            return (outcome, statement, reason), cited
        names, results = {name for name, _ in required[0]}, required[1]

        def is_wanted(found: dict) -> bool:
            # An entry of "named" has no job. A required check has runs, so only code scanning needs these entries.
            return found["tool"] in results or found.get("job") in names

        answer, cited = answer_on_release(release, release.lookup("security-tools"), is_wanted, listed(results))
        outcome, statement, reason = answer
        statement = f"{_requirement(found['branch'], *required, only_names=True)}. {statement}"
        if not required[0]:  # the lookup of the rules is not cited, for the reason that _rest_on gives
            statement = f"Today, {statement[0].lower()}{statement[1:]}"
        if reason is not Reason.NOT_THERE:
            return (outcome, statement, reason), cited
        if found["result"] == "not-allowed":
            return not_shown(f"{statement}. GitHub did not show evgraph all rules of the branch"), cited
        is_all_known = all(check.runs for check in checks) and _CODE_SCANNING.keys() >= set(scanning)
        if found["result"] == "looked" and is_all_known:
            return not_there(statement), cited
        more = "Something else is required today too, and evgraph could not tell whether it is a security check"
        return left_open(f"{statement}. {more}"), cited


# --- in the files of the release ---


class SecurityToolNamedInWorkflowRule(_ToolRule):
    """A workflow file at the release names a known security tool.

    It does not show that the tool ran. GitHub's default setup of CodeQL has no file.
    """

    id = "security-tool-named-in-workflow"
    name = "A workflow file names a security tool"
    evidence_strength = EvidenceStrength.FOUND_ONLY
    second_place = "files"

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        # The result of the lookup is also about the runs, which do not matter here.
        if named := lookup.attributes["named"]:
            return met(("The workflow file " if len(_files(named)) == 1 else "") + _naming(named)), [lookup]
        listing = release.lookup("files")
        none = "Evgraph did not recognize a known security tool in the workflow files at the release"
        hidden = [place for place in listing.attributes["unread_places"] if place.lower() == ".github"]
        if listing.attributes["result"] == "incomplete":
            return did_not_look(f"{none}, but {PARTIAL_LISTING}"), [lookup, listing]
        if hidden:
            return did_not_look(f"{none}, but {not_followed(hidden)}"), [lookup, listing]
        if unread := lookup.attributes["unread_workflows"]:
            return did_not_look(f"{none}, but it did not read {_count(unread, 'workflow file')}"), [lookup]
        return not_there(none), [lookup, listing]


class TestFolderFoundRule(_ToolRule):
    """The top folder has a folder with a usual name for tests. It does not show what is in it, or that tests ran."""

    __test__ = False  # no test class, whatever its name looks like to pytest

    id = "test-folder-found"
    name = "Test folder found"
    place = "files"
    evidence_strength = EvidenceStrength.FOUND_ONLY
    reasoning_class = EvidenceLevel.HEURISTIC

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        if folders := lookup.attributes["test_folders"]:
            what = "a folder" if len(folders) == 1 else "folders"
            return met(f"The top folder has {what} named {listed(folders)}"), [lookup]
        if lookup.attributes["result"] == "incomplete":
            return did_not_look(f"Test folder: could not tell, because {PARTIAL_LISTING}"), [lookup]
        if hidden := lookup.attributes["test_folders_not_followed"]:
            return did_not_look(f"Test folder: could not tell, because {not_followed(hidden)}"), [lookup]
        return not_there("No test folder that evgraph knows by its name in the top folder"), [lookup]
