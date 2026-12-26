"""Reads which known security tools GitHub shows as run for the released commit.

A workflow file says which step names a tool, and GitHub's record of the job says what became of that step.
Only the jobs of workflows that name a tool are asked for. What was not read is counted, so that nothing is
called absent because evgraph did not open it. GitHub may refuse any of these reads; every other failure
raises GitHubError.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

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
    job_fits,
    load_workflow,
    osv_callers,
    osv_result,
    recorded_steps,
    tools_in_workflow,
)

DEFAULT_SETUP = "dynamic/github-code-scanning/codeql"  # the path of GitHub's own runs of CodeQL, which have no file
MAX_RUNS = 10  # of one workflow
# Of the workflow files of one repository that are parsed, together. A text that aliases repeat counts each time.
MAX_CHARACTERS = 1_000_000
_JOBS_PER_PAGE = 30  # each job comes with all of its steps
_PERMISSION = "actions: read"

# A run for one of these events checks out the commit that GitHub names for it.
_EVENTS_OF_THE_COMMIT = frozenset({"push", "schedule", "workflow_dispatch", "release", "merge_group", "create"})
# "scan.yml@refs/heads/main". The name of a file can hold an "@" too.
_TAKEN_FROM = re.compile(r"(\.ya?ml|^dynamic/[^@]*)@.*", re.DOTALL)
_OSV_JOB = "osv-scan"  # the only job of OSV-Scanner's reusable workflows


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
    started_at: datetime | None  # of the job


@dataclass(frozen=True)
class NamedTool:
    """A tool that a workflow file at the release names."""

    tool: str
    kind: str
    workflow: str
    run_listed: bool | None  # whether GitHub lists a run of the file for the commit; None if it showed no runs
    callable: bool  # whether other workflows can call the file, whose runs then do not name it


@dataclass(frozen=True)
class ToolsRead:
    runs: OptionalRead  # how many runs GitHub lists for the commit
    found: tuple[ToolRun, ...]
    named: tuple[NamedTool, ...]
    unread_workflows: int  # files that did not come whole, or that name a tool and could not be parsed
    unread_runs: int  # runs of workflows with a tool whose jobs were not read


@dataclass(frozen=True)
class WorkflowFile:
    """A workflow file that names a tool."""

    path: str
    content: dict
    uses: dict[str, list[tuple[int, Use]]]  # see tools_in_workflow
    callers: dict[str, Use]  # see osv_callers

    @property
    def tools(self) -> list[tuple[str, str]]:
        """Tool and kind, each once."""
        uses = [*(use for steps in self.uses.values() for _, use in steps), *self.callers.values()]
        return list(dict.fromkeys((use.tool, use.kind) for use in uses))

    @property
    def is_callable(self) -> bool:
        trigger = self.content.get("on")
        return trigger == "workflow_call" or (isinstance(trigger, (dict, list)) and "workflow_call" in trigger)


def _workflow_file(path: str, content: dict) -> WorkflowFile:
    return WorkflowFile(path, content, tools_in_workflow(content), osv_callers(content))


def read_workflow(path: str, text: str) -> WorkflowFile | None:
    """The file with its tools, if any. None if it cannot be parsed."""
    content = load_workflow(text)
    return None if content is None else _workflow_file(path, content)


def _length_in_use(content: dict) -> int:
    """The length of the texts of all steps, with one that an alias repeats counted each time."""
    total = 0
    for job in map(table_of, content["jobs"].values()):
        steps = job.get("steps")
        for step in map(table_of, steps if isinstance(steps, list) else []):
            total += sum(len(text_of(value)) for part in (step, table_of(step.get("with"))) for value in part.values())
    return total


def _workflow_files(texts: Iterable[tuple[str, str | None]]) -> tuple[list[WorkflowFile], int]:
    """The files that name a tool, and how many could not be read."""
    files, unread, room = [], 0, MAX_CHARACTERS
    for path, text in texts:
        if text is None:
            unread += 1
            continue
        if not may_name_tool(text):
            continue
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
        file = _workflow_file(path, content)
        if file.tools:
            files.append(file)
    return files, unread


# --- one run ---


def _once(uses: Iterable[Use]) -> list[Use]:
    """One use for each tool and kind. One clear use is enough to show that the tool ran and finished."""
    found: dict[tuple[str, str], Use] = {}
    for use in uses:
        first = found.setdefault((use.tool, use.kind), use)
        if use.clear and not first.clear:
            found[use.tool, use.kind] = use
    return list(found.values())


def _osv_steps(file: WorkflowFile, job: dict) -> list[tuple[Use, dict | None]]:
    """The scan in a job of OSV-Scanner's reusable workflow, if a job of this file called it."""
    caller, _, called = job["name"].rpartition(" / ")
    if called != _OSV_JOB:
        return []
    uses = _of_job(file, file.callers, caller)
    if not uses:
        return []
    conclusion, is_clear = osv_result(job["steps"])
    # If several jobs can have called it, it counts as the one that proves least.
    use = replace(
        uses[0], clear=is_clear and all(use.clear for use in uses), other_code=any(use.other_code for use in uses)
    )
    has_scan = any(step["name"] == "Run scanner" for step in job["steps"])
    return [(use, {"conclusion": conclusion} if has_scan else None)]


def _of_job(file: WorkflowFile, named: dict[str, Any], recorded: str) -> list[Any]:
    """What `named` holds for each job of the file that GitHub can have recorded under this name."""
    jobs = ((text_of(key), job) for key, job in file.content["jobs"].items())
    return [named[job_id] for job_id, job in jobs if job_id in named and job_fits(job_id, job, recorded)]


def _recorded_uses(file: WorkflowFile, repo: str, job: dict) -> list[tuple[Use, dict | None]]:
    """The uses in a recorded job, each with the record of its step, or None if that was not found."""
    osv = _osv_steps(file, job)
    if osv:
        return osv
    fitting = _of_job(file, file.uses, job["name"])
    callers = _of_job(file, file.callers, job["name"])  # a call that has not started, or never did
    if not fitting and not callers:
        return []
    matched = recorded_steps(file.content, repo, job["name"], job["steps"]) if job["steps"] else None
    if matched is None:
        uses = [*(use for steps in fitting for _, use in steps), *callers]
        return [(use, None) for use in _once(uses)]
    job_id, records = matched
    by_step: dict[int, list[Use]] = {}
    for number, use in file.uses.get(job_id, []):
        by_step.setdefault(number, []).append(use)
    return [(use, records[number]) for number, uses in by_step.items() for use in _once(uses)]


def _result(job: dict, step: dict | None, use: Use, event: str) -> str:
    if job["conclusion"] in ("skipped", "cancelled"):
        return "not-run"
    if step is None:
        if job["conclusion"] is None:
            return "running"
        return "unclear" if job["steps"] else "steps-deleted"
    result = _BY_CONCLUSION.get(step["conclusion"], "unclear")
    if result != "finished":
        return result
    if use.other_code or event not in _EVENTS_OF_THE_COMMIT:
        return "other-code"
    return "finished" if use.clear else "unclear"


_BY_CONCLUSION = {
    None: "running",
    "success": "finished",
    "failure": "failed",
    "timed_out": "failed",
    "skipped": "not-run",
    "cancelled": "not-run",
}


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
        started_at=None if job["started_at"] is None else parse_github_time(job["started_at"]),
    )


def judge_run(file: WorkflowFile, repo: str, run: dict, jobs: list[dict]) -> list[ToolRun]:
    """The tools in the recorded jobs of a run. `file` is the workflow as it was at the commit of the run."""
    return [
        _tool_run(use, _result(job, step, use, run["event"]), file.path, run, job)
        for job in ({**job, "steps": job.get("steps") or []} for job in jobs)
        for use, step in _recorded_uses(file, repo, job)
    ]


def _judge_default_setup(run: dict, jobs: list[dict]) -> list[ToolRun]:
    """GitHub writes the steps of these runs itself, so the conclusion of the job says enough."""
    use = Use("CodeQL", CODE, clear=True)
    return [
        _tool_run(use, _BY_CONCLUSION.get(job["conclusion"], "unclear"), DEFAULT_SETUP, run, job) for job in jobs
    ]


# --- all runs of the released commit ---


def path_of(run: dict) -> str:
    """The path of the workflow file. GitHub can add the branch or tag that it was taken from."""
    return _TAKEN_FROM.sub(r"\1", run["path"])


def _newest(runs: list[dict]) -> list[dict]:
    """The newest runs of one workflow, but scheduled ones only after all others."""
    newest_first = sorted(runs, key=lambda run: parse_github_time(run["created_at"]), reverse=True)
    return sorted(newest_first, key=lambda run: run["event"] == "schedule")[:MAX_RUNS]


def read_jobs(client: Any, repo: str, run: dict) -> OptionalRead:
    path = f"/repos/{repo}/actions/runs/{run['id']}/jobs"
    return read_optional(lambda: client.get_all(path, {"per_page": _JOBS_PER_PAGE}, key="jobs"), _PERMISSION)


def read_tools(client: Any, snapshot: ReleaseSnapshot) -> ToolsRead:
    """The known tools in the workflows at the release, and in the runs that GitHub lists for its commit."""
    repo, commit = snapshot.repo, snapshot.range.release.commit_sha
    files, unread_workflows = _workflow_files(snapshot.files.workflows)
    listed = read_optional(
        lambda: client.get_all(f"/repos/{repo}/actions/runs", {"head_sha": commit}, key="workflow_runs"), _PERMISSION
    )
    runs_of: dict[str, list[dict]] = {}
    for run in listed.answer or ():
        runs_of.setdefault(path_of(run), []).append(run)

    by_path: dict[str, WorkflowFile | None] = {file.path: file for file in files}
    by_path[DEFAULT_SETUP] = None
    wanted = [(file, run) for path, file in by_path.items() for run in _newest(runs_of.get(path, []))]
    unread_runs = sum(len(runs_of.get(path, [])) for path in by_path) - len(wanted)

    pool = ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS)
    try:
        answers = list(pool.map(lambda pair: read_jobs(client, repo, pair[1]), wanted))
    finally:
        pool.shutdown(cancel_futures=True)  # after an error, do not send the requests still waiting

    found: list[ToolRun] = []
    for (file, run), jobs in zip(wanted, answers):
        if not jobs.allowed:
            unread_runs += 1
        elif file is None:
            found += _judge_default_setup(run, jobs.answer)
        else:
            found += judge_run(file, repo, run, jobs.answer)
    return ToolsRead(
        runs=replace(listed, answer=len(listed.answer)) if listed.allowed else listed,
        found=tuple(found),
        named=tuple(
            NamedTool(tool, kind, file.path, file.path in runs_of if listed.allowed else None, file.is_callable)
            for file in files
            for tool, kind in file.tools
        ),
        unread_workflows=unread_workflows,
        unread_runs=unread_runs,
    )
