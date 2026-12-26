"""Reads GitHub workflow files, and finds their steps in GitHub's record of a job. Pure functions."""

from __future__ import annotations

import re
from dataclasses import replace

import yaml

from evgraph.adapters._security_tools import (
    DEPENDENCIES,
    EXPRESSION,
    Use,
    inputs_of,
    is_on,
    osv_scans,
    table_of,
    text_of,
    tools_in_action,
    tools_in_script,
)

# What a file may cost. PyYAML needs up to 7 seconds for 1,000,000 characters, and 2 for an ordinary workflow.
MAX_LENGTH = 400_000
# Aliases let a short file hold very many steps, and use one long text very often. So these two count every use.
MAX_STEPS = 5_000
MAX_TEXT = 1_000_000


class _Loader(yaml.SafeLoader):
    """Reads only texts, empty values, lists and mappings. Numbers, dates and "on" stay the text they are.

    A tag that asks for another type is an error, and so is a merge key, which GitHub refuses too: merged
    mappings can grow without end. A key that is there twice is an error, as on GitHub.
    """

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        if any(key.tag == "tag:yaml.org,2002:merge" for key, _ in node.value):
            raise yaml.constructor.ConstructorError(None, None, "merge keys are not read", node.start_mark)

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        found = super().construct_mapping(node, deep=deep)
        if len(found) < len(node.value):
            raise yaml.constructor.ConstructorError(None, None, "a key is there twice", node.start_mark)
        return found


_Loader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag.endswith((":null", ":merge"))]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.yaml_constructors = {
    tag: construct
    for tag, construct in yaml.SafeLoader.yaml_constructors.items()
    if tag is None or tag.endswith((":null", ":str", ":seq", ":map"))
}


def _steps(job: object) -> list:
    steps = table_of(job).get("steps")
    return steps if isinstance(steps, list) else []


def _is_too_large(jobs: dict) -> bool:
    if sum(len(_steps(job)) for job in jobs.values()) > MAX_STEPS:
        return True
    lengths: dict[int, int] = {}  # by identity: a part that is used often is measured once

    def length(part: object) -> int:
        if id(part) not in lengths:
            items = table_of(part).items()
            lengths[id(part)] = sum(len(text_of(key)) + len(text_of(value)) for key, value in items)
        return lengths[id(part)]

    total = 0
    for job in jobs.values():
        for part in (job, *_steps(job)):
            total += length(part) + length(table_of(part).get("with"))
    return total > MAX_TEXT


def load_workflow(text: str) -> dict | None:
    """The content of a workflow file. None if it is no workflow, or none that evgraph can read."""
    if len(text) > MAX_LENGTH:
        return None
    try:
        found = yaml.load(text, _Loader)
    except Exception:  # a hostile text raises more than PyYAML's own errors, such as RecursionError
        return None
    jobs = table_of(found).get("jobs")
    return found if isinstance(jobs, dict) and not _is_too_large(jobs) else None


def is_scheduled(workflow: dict) -> bool:
    """Whether the file names a schedule for its runs."""
    trigger = workflow.get("on")
    return trigger == "schedule" or (isinstance(trigger, (dict, list)) and "schedule" in trigger)


# --- the tools of a file ---

_THIS_COMMIT = re.compile(r"\$\{\{\s*github\.sha\s*\}\}", re.IGNORECASE)
_THIS_REPOSITORY = re.compile(r"\$\{\{\s*github\.repository\s*\}\}", re.IGNORECASE)
_CHECKOUT_COMMAND = re.compile(r"\bgit\s+(?:checkout|switch|pull)\b|\bgh\s+pr\s+checkout\b")
_ONLY_PULL_REQUESTS = re.compile(r"(?:\$\{\{)?\s*github\.event_name\s*==\s*'pull_request'\s*(?:\}\})?")
_NOT_WINDOWS = re.compile(r"ubuntu|linux|macos", re.IGNORECASE)


def _is_strict(step: dict, job: dict, workflow: dict) -> bool:
    """Whether the shell of a step stops at the first command that fails."""
    defaults = (table_of(table_of(level.get("defaults")).get("run")) for level in (job, workflow))
    for level in (step, *defaults):
        if level.get("shell") is not None:
            return level["shell"] in ("bash", "sh")
    # The default shell of Windows does not stop. The name of an own runner need not tell its system.
    system = text_of(job.get("runs-on"))
    return "${{" not in system and _NOT_WINDOWS.search(system) is not None


def _checks_out_other_code(job: dict) -> bool:
    """Whether a step names another commit, or another repository in the main folder.

    A step only for pull requests does not count, because a run for one never counts for the released commit.
    GitHub's older template for CodeQL has such a step.
    """
    for step in map(table_of, _steps(job)):
        if _ONLY_PULL_REQUESTS.fullmatch(text_of(step.get("if")).strip()):
            continue
        if _CHECKOUT_COMMAND.search(text_of(step.get("run"))):
            return True
        if text_of(step.get("uses")).split("@")[0].lower() != "actions/checkout":
            continue
        inputs = inputs_of(step)
        repository = inputs.get("repository")
        ref = inputs.get("ref")
        if repository and inputs.get("path"):
            continue  # beside the main folder
        if repository and not _THIS_REPOSITORY.fullmatch(text_of(repository).strip()):
            return True
        if ref and not _THIS_COMMIT.fullmatch(text_of(ref).strip()):
            return True
    return False


def tools_in_workflow(workflow: dict) -> dict[str, list[tuple[int, Use]]]:
    """For each job that names a tool, by its id: the number of the step, counted from 0, and the use."""
    found = {}
    for job_id, job in workflow["jobs"].items():
        uses = []
        for number, step in enumerate(map(table_of, _steps(job))):
            if isinstance(step.get("run"), str):
                named = tools_in_script(step["run"], _is_strict(step, job, workflow))
            else:
                named = tools_in_action(step)
            uses += [(number, use) for use in dict.fromkeys(named)]
        if uses:
            other_code = _checks_out_other_code(job)
            steps = job["steps"]
            found[text_of(job_id)] = [
                (number, replace(use, clear=use.clear and not _may_fail(steps[number], job), other_code=other_code))
                for number, use in uses
            ]
    return found


def _may_fail(*levels: dict) -> bool:
    """Whether a failure of the step or of the job may be shown as a success."""
    return any(is_on(level.get("continue-on-error")) for level in levels)


# --- GitHub's record of a job ---


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _fixed_parts(written: str) -> tuple[str, ...]:
    """The texts before, between and after the expressions of a name."""
    return tuple(_one_line(part) for part in EXPRESSION.split(written))


def _parts_fit(parts: tuple[str, ...], text: str) -> bool:
    if len(parts) == 1:
        return parts[0] == text
    if not text.startswith(parts[0]) or not text.endswith(parts[-1]):
        return False
    at = len(parts[0])
    end = len(text) - len(parts[-1])
    for part in parts[1:-1]:
        at = text.find(part, at, end)
        if at < 0:
            return False
        at += len(part)
    return at <= end


def fits(written: str, recorded: str) -> bool:
    """Whether GitHub can have made `recorded` of a name in a file. An expression can be anything, also nothing."""
    return _parts_fit(_fixed_parts(written), _one_line(recorded))


def job_fits(job_id: str, job: dict, recorded: str) -> bool:
    """Whether GitHub can have recorded this job of a file under the name `recorded`."""
    name = text_of(job.get("name")) or job_id
    if fits(name, recorded):
        return True
    # Without an expression in the name, GitHub adds the values of the matrix: "build (linux, 3.12)".
    return "strategy" in job and "${{" not in name and recorded.startswith(f"{name} (") and recorded.endswith(")")


def _step_name(step: object, repo: str) -> str:
    """The name that GitHub gives to a step, still with its expressions. `repo` in the case that GitHub uses."""
    step = table_of(step)
    if step.get("name") is not None:
        return text_of(step["name"])
    action = text_of(step.get("uses"))
    if action.startswith("$/"):  # an action of this repository; GitHub writes it out with the commit
        return f"Run {repo}/{action[2:]}@${{{{ github.sha }}}}"
    if action:
        return f"Run {action}"
    lines = text_of(step.get("run")).strip().splitlines()
    return f"Run {lines[0]}" if lines else "Run"


def recorded_steps(workflow: dict, repo: str, name: str, steps: list[dict]) -> tuple[str, list[dict]] | None:
    """The job of the file with this recorded name, and GitHub's record of each of its steps.

    None unless exactly one way fits. The steps of a job follow one another in the record. Before and after
    them stand steps of GitHub's own.
    """
    records = [_one_line(step["name"]) for step in steps]
    # The caller may have written the repository in another case than GitHub.
    own = re.compile(rf"Run ({re.escape(repo)})/", re.IGNORECASE)
    repo = next((found[1] for found in map(own.match, records) if found), repo)
    known: dict[tuple[str, ...], int] = {}

    def places(step: object) -> int:
        """The records that fit a step, as the bits of a number. So all places are compared at once."""
        parts = _fixed_parts(_step_name(step, repo))
        if parts not in known:
            known[parts] = sum(1 << i for i, record in enumerate(records) if _parts_fit(parts, record))
        return known[parts]

    only = None
    for job_id, job in workflow["jobs"].items():
        written = _steps(job)
        if not written or len(written) > len(steps) or not job_fits(text_of(job_id), job, name):
            continue
        starts = (1 << (len(steps) - len(written) + 1)) - 1
        for i, step in enumerate(written):
            starts &= places(step) >> i
            if not starts:
                break
        if not starts:
            continue
        if only is not None or starts & (starts - 1):  # a second job, or a second place
            return None
        start = starts.bit_length() - 1
        only = (text_of(job_id), steps[start : start + len(written)])
    return only


# --- OSV-Scanner's reusable workflow ---

# https://github.com/google/osv-scanner-action
_OSV_REUSABLE = re.compile(
    r"google/osv-scanner-action/\.github/workflows/osv-scanner-reusable(?:-pr)?\.yml@.+", re.IGNORECASE
)


def osv_callers(workflow: dict) -> dict[str, Use]:
    """For each job that calls OSV-Scanner's reusable workflow, by its id: the use."""
    found = {}
    for job_id, job in workflow["jobs"].items():
        if not _OSV_REUSABLE.fullmatch(text_of(table_of(job).get("uses"))):
            continue
        inputs = inputs_of(job)
        if osv_scans(text_of(inputs.get("scan-args"))):
            other_code = bool(inputs.get("ref") or inputs.get("download-artifact"))
            found[text_of(job_id)] = Use("OSV-Scanner", DEPENDENCIES, not _may_fail(job), other_code)
    return found


def osv_result(steps: list[dict]) -> tuple[str | None, bool]:
    """The result of a job of OSV-Scanner's reusable workflow, and whether it is clear.

    Its scan step may fail without failing the job, so the result of that step says little. A later step runs
    only after such a failure, and fails if there are no results. Older versions do not have it.
    """
    results = {step["name"]: step["conclusion"] for step in steps}
    scan = results.get("Run scanner")
    control = results.get("Check that the scan completed")
    if scan == "success" and control in ("skipped", "success"):
        return "success", True
    if scan == "success" and control == "failure":
        return "failure", True
    return scan, False
