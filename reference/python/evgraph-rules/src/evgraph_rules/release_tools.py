"""Rules about known security tools: which ran on the released commit, and which on a schedule.

A rule speaks only when the adapter recorded its lookup. A tool outside the adapter's list is not recognized, so
no rule says that nothing ran. "Ran and finished" says nothing about what a tool found.
"""

from __future__ import annotations

from collections.abc import Callable

from evgraph_core import EvidenceGraph, EvidenceNode, EvidenceStrength, Finding, Reason

from evgraph_rules._release_graph import (
    MAX_LISTED,
    REASONING_CLASS,
    Answer,
    ReleaseGraph,
    finding,
    left_open,
    listed,
    met,
    not_shown,
    not_there,
    parse_time,
)
from evgraph_rules.release_checks import without_copies

CODE_ANALYSIS = "code-analysis"
DEPENDENCY_SCANNING = "dependency-scanning"
SECURITY_TESTING = "security-testing"
ALL_KINDS = frozenset({CODE_ANALYSIS, DEPENDENCY_SCANNING, SECURITY_TESTING})

_THE_COMMIT = "the released commit"
_REMOVES_OLD = "GitHub removes old runs after some time"
_CUT = "GitHub sent only part of the list of files or of workflow runs"
_NO_SCHEDULED = "Evgraph did not recognize a scheduled run of a known security tool"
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
    in_setup = [run for run in runs if run["workflow"].startswith("dynamic/")]
    in_files = _tools([run for run in runs if not run["workflow"].startswith("dynamic/")])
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

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        lookup = release.lookup(self.place)
        if lookup is None:
            return []
        (outcome, statement, reason), cited = self._answer(release, lookup)
        return [finding(self.id, outcome, statement, [release.target, *cited], reason)]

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

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        runs = release.linked(release.target.id, "HAS_SCHEDULED_TOOL_RUN")
        if finished := _newest_of_each_tool(_with_result(runs, "finished", "other-code")):
            failed = _with_result(runs, "failed")
            statement = _finished_on_schedule(_attributes(finished))
            if failed:
                of_failed = _attributes(failed)
                statement += f"; {_which_step(of_failed)} failed in {_on_a_schedule(of_failed)[0]}"
            return met(statement), [*finished, *failed]
        return _first_unsettled(runs, lookup, _on_a_schedule) or (_no_scheduled_run(lookup.attributes), [lookup])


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


def _no_scheduled_run(found: dict) -> Answer:
    schedules = found["schedules"]
    if refused := [entry for entry in schedules if entry["run_listed"] is None]:
        return not_shown(f"GitHub did not show evgraph the scheduled runs of {listed(_files(refused))}")
    if found["result"] == "not-allowed":
        return not_shown("GitHub did not show evgraph all scheduled workflow runs and their jobs")
    if found["result"] == "incomplete":
        return left_open(f"{_NO_SCHEDULED}, but it may not have seen all workflow files and scheduled runs")
    if with_run := _files([entry for entry in schedules if entry["run_listed"]]):
        runs, them = ("a scheduled run", "it") if len(with_run) == 1 else ("scheduled runs", "them")
        return left_open(
            f"GitHub lists {runs} of {listed(with_run)}, but evgraph did not recognize a known security tool in {them}"
        )
    if not schedules:
        return not_there(_NO_SCHEDULED)
    # Only completed runs are asked for, so one that is still going on may exist.
    if len(_files(schedules)) == 1:
        file, tools = _file(schedules[0]), listed(_tools(schedules))
        return not_there(f"{file} has a schedule and names {tools}, but GitHub lists no completed scheduled run of it")
    return not_there(
        f"{_naming(schedules, 'Workflow files with a schedule')}, "
        "but GitHub lists no completed scheduled run of these files"
    )
