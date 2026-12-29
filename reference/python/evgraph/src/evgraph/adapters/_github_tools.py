"""Reads which known security tools GitHub shows as run, for the released commit and on a schedule.

A workflow file says which step names a tool, and GitHub's record of the job says what became of that step.
Only the jobs of workflows that name a tool are asked for. What was not read is counted, so that nothing is
called absent because evgraph did not open it. GitHub may refuse any of these reads; every other failure
raises GitHubError.
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Collection, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Callable
from urllib.parse import quote

from evgraph.adapters._github_client import GitHubError
from evgraph.adapters._github_files import _text_batches, read_places
from evgraph.adapters._github_release_data import (
    PARALLEL_REQUESTS,
    OptionalRead,
    ReleaseSnapshot,
    parse_github_time,
    read_optional,
)
from evgraph.adapters._security_tools import CODE, Use, may_name_tool, table_of, text_of
from evgraph.adapters._workflows import (
    MAX_LENGTH,
    JobNames,
    called_files,
    is_scheduled,
    load_workflow,
    osv_callers,
    own_checkouts,
    osv_result,
    recorded_steps,
    tools_in_workflow,
)

DEFAULT_SETUP = "dynamic/github-code-scanning/codeql"  # the path of GitHub's own runs of CodeQL, which have no file
MAX_RUNS = 10  # of one workflow
# Of the workflow files of one repository that are parsed, together. A text that aliases repeat counts each time.
MAX_CHARACTERS = 1_000_000
MAX_SCHEDULED = 20  # workflow files whose scheduled runs are asked for
# Of the names of required checks with the names of jobs. An expression in the name of a job counts as one more,
# and so do each 50 characters of the required name.
MAX_NAME_COMPARISONS = 2_000_000
_JOBS_PER_PAGE = 30  # each job comes with all of its steps
_RUNS_PER_PAGE = 100
# GitHub sends no more runs for one commit, but still says how many there are:
# https://docs.github.com/en/rest/actions/workflow-runs
_MAX_LISTED_RUNS = 1_000
_PERMISSION = "actions: read"

# A run for one of these events checks out the commit that GitHub names for it.
_EVENTS_OF_THE_COMMIT = frozenset({"push", "schedule", "workflow_dispatch", "release", "merge_group", "create"})
# "scan.yml@refs/heads/main". The name of a file can hold an "@" too.
_TAKEN_FROM = re.compile(r"(\.ya?ml|^dynamic/[^@]*)@.*", re.DOTALL)
_COMMIT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_CALL = "/.github/workflows/"  # in each file that calls another one
_OSV_JOB = "osv-scan"  # the only job of OSV-Scanner's reusable workflows
_OSV_STEP = "Run scanner"


@dataclass(frozen=True)
class ToolRun:
    """What became of one step that names a tool, or of a tool whose step evgraph could not find in the record."""

    tool: str
    kind: str
    workflow: str
    job: str
    job_id: int
    run_id: int
    result: str  # finished, failed, not-run, running, other-code, unclear or steps-deleted
    event: str
    branch: str | None
    commit_sha: str
    run_started_at: datetime | None  # when the run was created, because a rerun changes GitHub's own "started"
    started_at: datetime | None  # of the job


@dataclass(frozen=True)
class NamedTool:
    """A tool that a workflow file at the release names."""

    tool: str
    kind: str
    workflow: str
    # Whether GitHub lists a run of the file for the commit. None if it showed no runs, or not all of them.
    run_listed: bool | None
    callable: bool  # whether other workflows can call the file, whose runs then do not name it


@dataclass(frozen=True)
class Schedule:
    """A tool in a workflow file at the release that also names a schedule."""

    tool: str
    kind: str
    workflow: str
    run_listed: bool | None  # whether GitHub lists a completed scheduled run of the file; None if it refused


@dataclass(frozen=True)
class Called:
    """A tool in a workflow file at the release that another file, which names a schedule but no tool, can start."""

    tool: str
    kind: str
    workflow: str
    called_by: str  # the file with the schedule, which can also start the other one through further files


@dataclass(frozen=True)
class ToolsRead:
    runs: OptionalRead  # how many runs GitHub lists for the commit
    found: tuple[ToolRun, ...]
    named: tuple[NamedTool, ...]
    unread_workflows: int  # files that did not come whole, or that name a tool and could not be parsed
    unread_runs: int  # runs of workflows with a tool whose jobs were not read
    all_runs_listed: bool = True  # False if there are more runs than GitHub lists
    # Whether GitHub lists a run of CodeQL's default setup for the commit. None if it showed no runs, or not all.
    default_setup_listed: bool | None = False
    scheduled: tuple[ToolRun, ...] = ()  # in the newest scheduled run of each file in `schedules`
    schedules: tuple[Schedule, ...] = ()
    called: tuple[Called, ...] = ()
    scheduled_refused: bool = False  # GitHub refused the scheduled runs of a file, or the jobs of one
    # Files with a tool and a schedule that were not asked about, files at the commit of a scheduled run that were
    # not read, and files at the release that call others and were not read.
    scheduled_unread: int = 0
    scheduled_permission: str | None = None  # the one that the token lacks for these reads, if GitHub said so
    other_jobs: tuple[str, ...] = ()  # required checks whose name a job without a tool can have too


@dataclass(frozen=True)
class WorkflowFile:
    """A workflow file with the tools that it names."""

    path: str
    content: dict
    uses: dict[str, list[tuple[int, Use]]]  # see tools_in_workflow
    callers: dict[str, Use]  # see osv_callers
    checkouts: dict[str, list[int]]  # of each job, see own_checkouts
    names: JobNames = field(compare=False, repr=False)
    # The answers of _find_steps, because the jobs of a matrix mostly have equal steps.
    matches: dict[tuple, tuple[str, list[int]] | None] = field(default_factory=dict, compare=False, repr=False)

    @property
    def tools(self) -> list[tuple[str, str]]:
        """Tool and kind, each once."""
        uses = [*(use for steps in self.uses.values() for _, use in steps), *self.callers.values()]
        return list(dict.fromkeys((use.tool, use.kind) for use in uses))

    @property
    def is_callable(self) -> bool:
        return "workflow_call" in self._triggers

    @property
    def is_only_called(self) -> bool:
        """Whether it has no runs of its own. GitHub then names its jobs "caller / job"."""
        return self.is_callable and all(trigger == "workflow_call" for trigger in self._triggers)

    @property
    def _triggers(self) -> list:
        triggers = self.content.get("on")
        return list(triggers) if isinstance(triggers, (dict, list)) else [triggers]


def _workflow_file(path: str, content: dict) -> WorkflowFile:
    jobs = content["jobs"]
    checkouts = {text_of(job_id): own_checkouts(job) for job_id, job in jobs.items()}
    return WorkflowFile(path, content, tools_in_workflow(content), osv_callers(content), checkouts, JobNames(jobs))


def _length_in_use(content: dict) -> int:
    """The length of the texts of all steps, with one that an alias repeats counted each time."""
    total = 0
    for job in map(table_of, content["jobs"].values()):
        steps = job.get("steps")
        for step in map(table_of, steps if isinstance(steps, list) else []):
            total += sum(len(text_of(value)) for part in (step, table_of(step.get("with"))) for value in part.values())
    return total


def _workflow_files(texts: Iterable[tuple[str, str | None]]) -> tuple[list[WorkflowFile], int]:
    """The files that may name a tool, and how many could not be read. A text is None if it did not come whole."""
    texts = list(texts)
    files, unread = _parsed((path, text) for path, text in texts if text is not None and may_name_tool(text))
    return files, unread + sum(text is None for _, text in texts)


def _parsed(texts: Iterable[tuple[str, str]]) -> tuple[list[WorkflowFile], int]:
    """The files that can be parsed, up to MAX_CHARACTERS together, and the number of the others."""
    files, unread, room = [], 0, MAX_CHARACTERS
    for path, text in texts:
        content = None
        if len(text) <= min(MAX_LENGTH, room):
            content = load_workflow(text)
            length = len(text) if content is None else max(len(text), _length_in_use(content))
            if length > room:
                content = None
            room = max(0, room - length)
        if content is None:
            unread += 1
            continue
        files.append(_workflow_file(path, content))
    return files, unread


# --- one run ---


def _once(uses: Iterable[Use]) -> list[Use]:
    """One use for each tool and kind, the one that shows most: that the tool finished, and for this code."""
    found: dict[tuple[str, str], Use] = {}
    for use in uses:
        first = found.setdefault((use.tool, use.kind), use)
        if (use.clear, not use.other_code) > (first.clear, not first.other_code):
            found[use.tool, use.kind] = use
    return list(found.values())


def _find_steps(file: WorkflowFile, repo: str, keys: list[object], job: dict) -> tuple[str, list[int]] | None:
    """The one of these jobs that has the recorded steps, and the place of each of its steps in the record."""
    names = tuple(step["name"] for step in job["steps"])
    question = (tuple(keys), names)
    if question not in file.matches:
        jobs = file.content["jobs"]
        numbered = [{"name": name, "at": at} for at, name in enumerate(names)]
        found = recorded_steps({"jobs": {key: jobs[key] for key in keys}}, repo, job["name"], numbered)
        file.matches[question] = None if found is None else (found[0], [step["at"] for step in found[1]])
    return file.matches[question]


@dataclass(frozen=True)
class _Recorded:
    """A use in a recorded job."""

    use: Use
    step: dict | None  # its record; None if that was not found
    certain: bool = True  # False if the recorded job can be one that does not name the tool


def _recorded_uses(file: WorkflowFile, repo: str, job: dict) -> list[_Recorded]:
    fitting = file.names.fitting(job["name"])
    ids = [text_of(key) for key, _ in fitting]
    if not any(job_id in file.uses or job_id in file.callers for job_id in ids):
        return []
    matched = _find_steps(file, repo, [key for key, _ in fitting], job) if job["steps"] else None
    if matched is not None:
        job_id, places = matched
        checkouts = [n for n in file.checkouts[job_id] if job["steps"][places[n]]["conclusion"] != "skipped"]
        first = min(checkouts, default=len(places))
        by_step: dict[int, list[Use]] = {}
        for number, use in file.uses.get(job_id, []):
            if number < first and not use.fetches:
                use = replace(use, other_code=True)
            by_step.setdefault(number, []).append(use)
        return [
            _Recorded(use, job["steps"][places[number]]) for number, uses in by_step.items() for use in _once(uses)
        ]

    if any(kind == "exact" for _, kind in fitting):
        ids = [text_of(key) for key, kind in fitting if kind != "expression"]
    scan = _osv_scan(file, ids, job)
    if scan is not None:
        return [scan]
    uses_of = [[*(use for _, use in file.uses.get(job_id, [])), *_caller(file, job_id)] for job_id in ids]
    return [
        _Recorded(use, None, all(any(_is_same(use, other) for other in uses) for uses in uses_of))
        for use in _once(use for uses in uses_of for use in uses)
    ]


def _is_same(use: Use, other: Use) -> bool:
    return (use.tool, use.kind) == (other.tool, other.kind)


def _caller(file: WorkflowFile, job_id: str) -> list[Use]:
    return [file.callers[job_id]] if job_id in file.callers else []


def _osv_scan(file: WorkflowFile, ids: list[str], job: dict) -> _Recorded | None:
    """The scan in a job of OSV-Scanner's reusable workflow, if only that can be the recorded job."""
    uses = [use for job_id in ids for use in _caller(file, job_id)]
    has_scan = any(step["name"] == _OSV_STEP for step in job["steps"])
    if not has_scan or len(uses) < len(ids) or job["name"].rpartition(" / ")[2] != _OSV_JOB:
        return None
    conclusion, is_clear = osv_result(job["steps"])
    # If several jobs can have called it, it counts as the one that proves least.
    is_clear = is_clear and all(use.clear for use in uses)
    use = replace(uses[0], clear=is_clear, other_code=any(use.other_code for use in uses))
    return _Recorded(use, {"conclusion": conclusion})


def _result(job: dict, recorded: _Recorded, event: str) -> str:
    if not recorded.certain:
        return "unclear"
    # The conclusion of the step comes first: a job can be cancelled after the step ended.
    is_open = recorded.step is None or recorded.step["conclusion"] is None
    if is_open and job["conclusion"] in ("skipped", "cancelled"):
        return "not-run"
    if recorded.step is None:
        if job["conclusion"] is None:
            return "running"
        return "unclear" if job["steps"] else "steps-deleted"
    result = _BY_CONCLUSION.get(recorded.step["conclusion"], "unclear")
    if result == "running" and job["conclusion"] is not None:  # GitHub does not say how the step ended
        return "unclear"
    if result != "finished":
        return result
    if not recorded.use.clear:  # first, because a scheduled run of other code still counts for something
        return "unclear"
    return "other-code" if recorded.use.other_code or event not in _EVENTS_OF_THE_COMMIT else "finished"


_BY_CONCLUSION = {
    None: "running",
    "success": "finished",
    "failure": "failed",
    "timed_out": "failed",
    "skipped": "not-run",
    "cancelled": "not-run",
}


def _created_at(run: dict) -> datetime | None:
    created = run.get("created_at")
    return None if created is None else parse_github_time(created)


def _tool_run(use: Use, result: str, path: str, run: dict, job: dict) -> ToolRun:
    return ToolRun(
        tool=use.tool,
        kind=use.kind,
        workflow=path,
        job=job["name"],
        job_id=job["id"],
        run_id=run["id"],
        result=result,
        event=run["event"],
        branch=run["head_branch"],
        commit_sha=run["head_sha"],
        run_started_at=_created_at(run),
        started_at=None if job["started_at"] is None else parse_github_time(job["started_at"]),
    )


def judge_run(file: WorkflowFile, repo: str, run: dict, jobs: list[dict]) -> list[ToolRun]:
    """The tools in the recorded jobs of a run. `file` is the workflow as it was at the commit of the run.

    `run` has passed checked_run, and `jobs` come from read_jobs.
    """
    return [
        _tool_run(recorded.use, _result(job, recorded, run["event"]), file.path, run, job)
        for job in jobs
        for recorded in _recorded_uses(file, repo, job)
    ]


def _judge_default_setup(run: dict, jobs: list[dict]) -> list[ToolRun]:
    """GitHub writes the steps of these runs itself, so the conclusion of the job says enough."""
    use = Use("CodeQL", CODE, clear=True)
    # The event is "dynamic" for all of them. Only the branch tells that a pull request started one.
    for_pull = (run["head_branch"] or "").startswith("refs/pull/")
    found = []
    for job in jobs:
        result = _BY_CONCLUSION.get(job["conclusion"], "unclear")
        if result == "finished" and for_pull:
            result = "other-code"
        found.append(_tool_run(use, result, DEFAULT_SETUP, run, job))
    return found


# --- all runs of the released commit ---


def _check(is_expected: bool, what: str) -> None:
    if not is_expected:
        raise TypeError(f"unexpected form of {what}")


def _is_number(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def checked_run(run: dict) -> dict:
    """The run, if what evgraph takes from it has the form that GitHub documents."""
    _check(_is_number(run["id"]), "the id of a run")
    _check(all(isinstance(run[name], str) for name in ("path", "event", "head_sha")), "a run")
    _check(_COMMIT_ID.fullmatch(run["head_sha"]) is not None, "the commit of a run")
    _check(run["head_branch"] is None or isinstance(run["head_branch"], str), "the branch of a run")
    _created_at(run)
    return run


def _checked_job(job: dict) -> dict:
    """The same for a job, always with a list of steps."""
    steps = job.get("steps")
    _check(_is_number(job["id"]) and isinstance(job["name"], str), "a job")
    _check(steps is None or isinstance(steps, list), "the steps of a job")
    _check(all(isinstance(step["name"], str) for step in steps or ()), "a step")
    for each in (job, *(steps or ())):
        _check(each["conclusion"] is None or isinstance(each["conclusion"], str), "a conclusion")
    return {**job, "steps": steps or []}


def path_of(run: dict, files: Collection[str] = ()) -> str:
    """The path of the workflow file. GitHub can add the branch or tag that it was taken from.

    `files` are the paths of known files, because the name of a file can look like one with a branch.
    """
    path = run["path"]
    for at in (len(path), *(found.start() for found in reversed(list(re.finditer("@", path))))):
        if path[:at] in files:
            return path[:at]
    return _TAKEN_FROM.sub(r"\1", path)


def _newest(runs: list[dict]) -> list[dict]:
    """The newest runs of one workflow, but scheduled ones only after all others."""
    newest_first = sorted(runs, key=lambda run: parse_github_time(run["created_at"]), reverse=True)
    return sorted(newest_first, key=lambda run: run["event"] == "schedule")[:MAX_RUNS]


def read_jobs(client: Any, repo: str, run: dict) -> OptionalRead:
    path = f"/repos/{repo}/actions/runs/{run['id']}/jobs"
    params = {"per_page": _JOBS_PER_PAGE}
    return read_optional(
        lambda: [_checked_job(job) for job in client.get_all(path, params, key="jobs")], _PERMISSION
    )


def _listed_runs(client: Any, repo: str, commit: str) -> tuple[int, list[dict]]:
    """How many runs the commit has, and those that GitHub lists, which are the newest 1,000.

    The pages are asked for by number: the last one links to a next page, which then says that there are 0 runs.
    """
    path = f"/repos/{repo}/actions/runs"
    runs: list[dict] = []
    page = 0
    while True:
        page += 1
        answer = client.get(path, {"head_sha": commit, "per_page": _RUNS_PER_PAGE, "page": page})
        total, listed = answer["total_count"], answer["workflow_runs"]
        _check(_is_number(total) and isinstance(listed, list), "a list of runs")
        runs += map(checked_run, listed)
        expected = min(total, _MAX_LISTED_RUNS)
        if not listed or len(runs) >= expected:
            break
    if len(runs) != expected:
        raise GitHubError(f"GitHub sent {len(runs)} of {expected} workflow runs. Run the command again.")
    if len({run["id"] for run in runs}) < len(runs):  # a new run moved the others, so one can be missing
        raise GitHubError("GitHub sent a workflow run twice. Run the command again.")
    _check(all(run["head_sha"] == commit for run in runs), "a list of runs of one commit")
    return total, runs


def _in_parallel(read: Callable[[Any], Any], items: Iterable[Any]) -> list:
    pool = ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS)
    try:
        return list(pool.map(read, items))
    finally:
        pool.shutdown(cancel_futures=True)  # after an error, do not send the requests still waiting


# --- on a schedule ---


def _newest_scheduled(client: Any, repo: str, path: str) -> dict | None:
    """The newest completed scheduled run of a workflow file, or None if GitHub lists none."""
    name = quote(path.rpartition("/")[2], safe="")
    answer = client.get(
        f"/repos/{repo}/actions/workflows/{name}/runs", {"event": "schedule", "status": "completed", "per_page": 1}
    )
    total, listed = answer["total_count"], answer["workflow_runs"]
    _check(_is_number(total) and isinstance(listed, list) and len(listed) == min(total, 1), "a list of scheduled runs")
    if not listed:
        return None
    run = checked_run(listed[0])
    _check(run["event"] == "schedule" and path_of(run, (path,)) == path, "a scheduled run of this workflow")
    return run


def _whole_text(answer: dict | None) -> str | None:
    if not answer:  # null where the path does not exist, and an empty object where it is no file
        return None
    text, is_cut = answer["text"], answer["isTruncated"]
    _check(isinstance(is_cut, bool) and (text is None or isinstance(text, str)), "a file")
    return None if is_cut else text


def _files_at(client: Any, repo: str, runs: dict[str, dict], sizes: dict[str, int]) -> list[tuple[str, str | None]]:
    """The path and text of each workflow at the commit of its run. `sizes` are those at the release."""

    def read(paths: list[str]) -> list[tuple[str, str | None]]:
        places = [(runs[path]["head_sha"], path) for path in paths]
        answers = read_optional(lambda: read_places(client, repo, places), None).answer or [None] * len(paths)
        return [(path, _whole_text(answer)) for path, answer in zip(paths, answers)]

    # One query, unless the files are many or large.
    batches = _text_batches({path: sizes[path] for path in runs})
    return [each for batch in _in_parallel(read, batches) for each in batch]


def _with_schedules(
    client: Any, repo: str, files: list[WorkflowFile], sizes: dict[str, int], read: ToolsRead
) -> ToolsRead:
    """Adds the newest scheduled run of the first MAX_SCHEDULED of these files with a schedule. `files` name a tool.

    A run is judged with the file at its own commit, which can differ from the one at the release.
    """

    def newest(file: WorkflowFile) -> OptionalRead:
        return read_optional(lambda: _newest_scheduled(client, repo, file.path), _PERMISSION)

    files = [file for file in files if is_scheduled(file.content)]
    not_asked = len(files[MAX_SCHEDULED:])
    files = files[:MAX_SCHEDULED]
    listed = _in_parallel(newest, files)
    runs = {file.path: answer.answer for file, answer in zip(files, listed) if answer.answer is not None}
    jobs = dict(zip(runs, _in_parallel(lambda run: read_jobs(client, repo, run), runs.values())))
    at_the_run, unread = _workflow_files(_files_at(client, repo, runs, sizes))
    answers = [*listed, *jobs.values()]
    return replace(
        read,
        scheduled=tuple(
            found
            for file in at_the_run
            if jobs[file.path].allowed
            for found in judge_run(file, repo, runs[file.path], jobs[file.path].answer)
        ),
        schedules=tuple(
            Schedule(tool, kind, file.path, file.path in runs if answer.allowed else None)
            for file, answer in zip(files, listed)
            for tool, kind in file.tools
        ),
        scheduled_refused=not all(answer.allowed for answer in answers),
        scheduled_unread=read.scheduled_unread + not_asked + unread,
        scheduled_permission=next((each.missing_permission for each in answers if each.missing_permission), None),
    )


def _called(files: list[WorkflowFile], repo: str) -> tuple[Called, ...]:
    """For each file with a schedule and without a tool, the tools of the nearest file with one that it can start.

    A file with a tool and a schedule is left out, because its own scheduled runs are asked for.
    """
    callers: dict[str, list[WorkflowFile]] = {}
    for file in files:
        for path in called_files(file.content, repo):
            callers.setdefault(path, []).append(file)
    with_tool = {file.path: file for file in files if file.tools and file.is_callable}
    starts: dict[str, str] = {}  # a file -> the nearest one with a tool that it can start
    to_visit = deque((path, path) for path in with_tool)
    while to_visit:
        path, target = to_visit.popleft()
        for caller in callers.get(path, ()):
            if caller.path not in starts:
                starts[caller.path] = target
                if caller.is_callable:
                    to_visit.append((caller.path, target))
    return tuple(
        Called(tool, kind, starts[file.path], file.path)
        for file in files
        if file.path in starts and not file.tools and is_scheduled(file.content)
        for tool, kind in with_tool[starts[file.path]].tools
    )


# --- names of required checks ---


def _other_jobs(names: Iterable[str], files: list[WorkflowFile], found: Iterable[ToolRun]) -> tuple[str, ...]:
    """Those of these names that a job without a known tool can have too.

    A job whose name is only an expression can have any name, so it counts only if no job with a tool has the
    name as it is written. The jobs of CodeQL's default setup have no file, and are known from their record.
    A name that is not compared, because of MAX_NAME_COMPARISONS, counts as one that another job can have.
    """
    files = [file for file in files if not file.is_only_called]
    size, room = sum(file.names.size for file in files), MAX_NAME_COMPARISONS
    in_setup = {run.job for run in found if run.workflow == DEFAULT_SETUP}
    others = []
    for name in names:
        cost = size * (1 + len(name) // 50)
        if cost > room:
            others.append(name)
            continue
        room -= cost
        with_tool, without = {"exact"} if name in in_setup else set(), set()
        for file in files:
            for key, kind in file.names.fitting(name):
                has_tool = text_of(key) in file.uses or text_of(key) in file.callers
                (with_tool if has_tool else without).add(kind)
        if without - {"expression"} or (without and "exact" not in with_tool):
            others.append(name)
    return tuple(others)


# --- all of it ---


def read_tools(client: Any, snapshot: ReleaseSnapshot) -> ToolsRead:
    """The known tools in the workflows at the release, in the runs that GitHub lists for its commit, and in the
    newest scheduled runs of these workflows."""
    repo, commit = snapshot.repo, snapshot.range.release.commit_sha
    texts = snapshot.files.workflows
    readable, unread_workflows = _workflow_files(texts)
    files = [file for file in readable if file.tools]
    listed = read_optional(lambda: _listed_runs(client, repo, commit), _PERMISSION)
    total, runs = listed.answer or (None, [])
    all_listed = listed.allowed and total == len(runs)
    paths = {path for path, _ in snapshot.files.workflows}
    runs_of: dict[str, list[dict]] = {}
    for run in runs:
        runs_of.setdefault(path_of(run, paths), []).append(run)

    by_path: dict[str, WorkflowFile | None] = {file.path: file for file in files}
    by_path[DEFAULT_SETUP] = None
    wanted = [(file, run) for path, file in by_path.items() for run in _newest(runs_of.get(path, []))]
    unread_runs = sum(len(runs_of.get(path, [])) for path in by_path) - len(wanted)

    answers = _in_parallel(lambda pair: read_jobs(client, repo, pair[1]), wanted)
    found: list[ToolRun] = []
    for (file, run), jobs in zip(wanted, answers):
        if not jobs.allowed:
            unread_runs += 1
        elif file is None:
            found += _judge_default_setup(run, jobs.answer)
        else:
            found += judge_run(file, repo, run, jobs.answer)

    # The files without a tool matter only if they can start one that has a tool, or if a check is required.
    others = [(path, text) for path, text in texts if text is not None and not may_name_tool(text)]
    calling = [each for each in others if _CALL in each[1]] if any(file.is_callable for file in files) else []
    callers, unread_callers = _parsed(calling)
    readable += callers
    called = _called(readable, repo)
    required = snapshot.settings.rules.required_checks
    if required:
        done = {path for path, _ in calling}
        readable += _parsed((path, text) for path, text in others if path not in done)[0]
    read = ToolsRead(
        runs=replace(listed, answer=total),
        found=tuple(found),
        named=tuple(
            NamedTool(tool, kind, file.path, file.path in runs_of or (False if all_listed else None), file.is_callable)
            for file in files
            for tool, kind in file.tools
        ),
        unread_workflows=unread_workflows,
        unread_runs=unread_runs,
        all_runs_listed=all_listed or not listed.allowed,
        default_setup_listed=DEFAULT_SETUP in runs_of or (False if all_listed else None),
        called=called,
        scheduled_unread=unread_callers,
        other_jobs=_other_jobs(required, readable, found),
    )
    return _with_schedules(client, repo, files, {path: len(text or "") for path, text in texts}, read)
