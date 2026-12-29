"""Reads GitHub workflow files, and finds their steps in GitHub's record of a job. Pure functions."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterator
from dataclasses import replace
from functools import lru_cache

import yaml

from evgraph.adapters._security_tools import (
    EXPRESSION,
    Use,
    inputs_of,
    is_on,
    osv_scanner,
    table_of,
    text_of,
    tools_in_action,
    tools_in_script,
    without_expressions,
)

# What a file may cost. The time of PyYAML grows with the length, and also with the depth of open lists.
MAX_LENGTH = 350_000
MAX_DEPTH = 20
# Aliases let a short file hold very many steps, and use one long text very often. So these two count every use.
MAX_STEPS = 5_000
MAX_TEXT = 500_000
# Every recorded job is compared with the names of all jobs of the file.
MAX_JOBS = 500
MAX_NAME = 1_000


class _Loader(yaml.SafeLoader):
    """Reads only texts, empty values, lists and mappings. Numbers, dates and "on" stay the text they are.

    A tag that asks for another type is an error, and so is a merge key, which GitHub refuses too: merged
    mappings can grow without end. A key that is there twice is an error, as on GitHub, and so is a list or
    mapping deeper than MAX_DEPTH.
    """

    depth = 0

    def compose_node(self, parent: yaml.Node | None, index: object) -> yaml.Node:
        # The text is read piece by piece, so what follows the place that is too deep costs nothing.
        if self.depth > MAX_DEPTH:
            raise yaml.composer.ComposerError(None, None, "nested too deep", self.peek_event().start_mark)
        self.depth += 1
        node = super().compose_node(parent, index)
        self.depth -= 1
        return node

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
    if len(jobs) > MAX_JOBS:
        return True
    if any(max(len(text_of(key)), len(text_of(table_of(job).get("name")))) > MAX_NAME for key, job in jobs.items()):
        return True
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
    if not isinstance(jobs, dict) or not all(map(text_of, jobs)):  # each job needs an id
        return None
    return None if _is_too_large(jobs) else found


def is_scheduled(workflow: dict) -> bool:
    """Whether the file names a schedule for its runs, with at least one time."""
    return bool(table_of(workflow.get("on")).get("schedule"))


def called_files(workflow: dict, repo: str) -> set[str]:
    """The paths of the workflow files of this repository that the jobs of a file call.

    A call that names the repository also names a commit, so the file there can differ from the one at the release.
    """
    file = r"(\.github/workflows/[^/@]+\.ya?ml)"
    own = re.compile(rf"[.$]/{file}|(?i:{re.escape(repo)})/{file}@.+")
    calls = (own.fullmatch(text_of(table_of(job).get("uses"))) for job in workflow["jobs"].values())
    return {call[1] or call[2] for call in calls if call}


# --- the tools of a file ---

_THIS_COMMIT = re.compile(r"\$\{\{\s*github\.sha\s*\}\}", re.IGNORECASE)
_THIS_REPOSITORY = re.compile(r"\$\{\{\s*github\.repository\s*\}\}", re.IGNORECASE)
_ONLY_PULL_REQUESTS = re.compile(r"(?:\$\{\{)?\s*github\.event_name\s*==\s*'pull_request'\s*(?:\}\})?")
_CODEQL_STEP = re.compile(r"github/codeql-action/", re.IGNORECASE)
_NOT_WINDOWS = re.compile(r"ubuntu|linux|macos", re.IGNORECASE)


_SHELL_OPTION = re.compile(r"--login|--noprofile|--norc|-[elux]+")
_SHELL_SETTING = re.compile(r"-[elux]*o")
_SETTINGS = frozenset({"errexit", "nounset", "pipefail", "xtrace"})
# A longer name of a shell or folder in the defaults of a job is not read.
_SETTING_LENGTH = 1_000


def _default(name: str, *levels: dict) -> object:
    """A setting for all scripts of a job, or else of the workflow."""
    for level in levels:
        value = table_of(table_of(level.get("defaults")).get("run")).get(name)
        if value is not None:
            return value
    return None


def _stops_at_failure(shell: object) -> bool | None:
    """Whether a shell stops at the first command that fails. None if it need not run the script at all."""
    if shell in ("bash", "sh"):
        return True
    if shell in ("pwsh", "powershell", "cmd"):
        return False
    words = shell.split() if isinstance(shell, str) and len(shell) <= _SETTING_LENGTH else []
    if len(words) < 2 or words[0] not in ("bash", "sh", "/bin/bash", "/bin/sh") or words[-1] != "{0}":
        return None
    strict = False
    options = iter(words[1:-1])
    for option in options:
        if _SHELL_SETTING.fullmatch(option):
            setting = next(options, "")
            if setting not in _SETTINGS:
                return None
            strict = strict or setting == "errexit"
        elif not _SHELL_OPTION.fullmatch(option):
            return None
        strict = strict or ("e" in option and not option.startswith("--"))
    return strict


# Commands of git that put other code in place of the one that was checked out.
_CHANGES_CODE = frozenset(
    {"checkout", "switch", "pull", "merge", "rebase", "cherry-pick", "revert", "am", "restore", "read-tree"}
)
_GIT = re.compile(r"\b(?:git|gh)[ \t][^;&|()`\n]*")
# A line that is a comment. One with a quote may be the end of a text, with a command after it.
_COMMENT = re.compile(r"^[ \t]*#[^\n'\"]*(?:\n|\Z)", re.MULTILINE)
_GIT_VALUES = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"})
_CLONE_VALUES = frozenset(
    {
        "-b", "--branch", "--depth", "-o", "--origin", "-c", "--config", "-j", "--jobs", "--filter", "--reference",
        "--reference-if-able", "--separate-git-dir", "--template", "--shallow-since", "--shallow-exclude", "-u",
        "--upload-pack", "--revision", "--bundle-uri", "--server-option",
    }
)  # fmt: skip


_WORKTREE_VALUES = frozenset({"-b", "-B", "--reason"})


def _without_options(words: list[str], values: frozenset[str]) -> list[str]:
    """The words after the options at the start. `values`: options with a value in the next word."""
    at = 0
    while at < len(words) and words[at].startswith("-"):
        at += 2 if words[at] in values else 1
    return words[at:]


def _archive_folders(text: str) -> Iterator[str]:
    """The folders of "git archive ... | tar -x -C FOLDER". "" is the one where the command runs."""
    for command in re.split(r"[;&\n]", text):
        parts = [[word.strip("'\"") for word in part.split()] for part in command.split("|")]
        for before, after in zip(parts, parts[1:]):
            if "git" not in before or "archive" not in before or after[:1] != ["tar"]:
                continue
            folder = ""
            for option, value in zip(after[1:], [*after[2:], ""]):
                if re.fullmatch(r"-\w*C|--directory", option):
                    folder = value
                elif option.startswith("--directory="):
                    folder = option.partition("=")[2]
            yield folder


def _clone_folder(words: list[str]) -> str:
    """The folder that "git clone" with these words writes to."""
    plain = []
    while words := _without_options(words, _CLONE_VALUES):
        plain.append(words[0])
        words = words[1:]
        if len(plain) == 2:
            return plain[1]
    return plain[0].rstrip("/").rsplit("/", 1)[-1].removesuffix(".git") if plain else ""


def _changes_code(words: list[str]) -> bool:
    """Whether git with these words puts other code in place."""
    if words[:1] == ["reset"]:
        return not {"--hard", "--merge", "--keep"}.isdisjoint(words)
    if words[:2] == ["submodule", "update"]:
        return "--remote" in words
    return bool(words) and words[0] in _CHANGES_CODE


def _folders_of_script(text: str) -> Iterator[tuple[str, bool]]:
    """The folders in which the git commands of a script put other code. "" is the main folder.

    With each one, whether it is a new clone. The raw text is searched, also inside quotes: a text can be a
    script for another shell. Only lines that are comments are left out.
    """
    if "git" not in text and "gh" not in text:
        return
    text = without_expressions(_RUNNER_TEMP.sub("$RUNNER_TEMP", text))
    text = re.sub(r"\\\r?\n", "", _COMMENT.sub("", text))
    if "archive" in text:
        yield from ((folder, True) for folder in _archive_folders(text))  # other code, as in a clone
    for command in _GIT.findall(text):
        words = [word.strip("'\"") for word in command.split()]
        if words[0] == "gh":
            if words[1:3] == ["pr", "checkout"]:
                yield "", False
            elif words[1:3] == ["repo", "clone"]:
                yield _clone_folder(words[3:]), True
            continue
        rest = _without_options(words[1:], _GIT_VALUES)
        if rest[:1] == ["clone"]:
            yield _clone_folder(rest[1:]), True
        elif rest[:2] == ["worktree", "add"]:
            yield "".join(_without_options(rest[2:], _WORKTREE_VALUES)[:1]), True
        elif _changes_code(rest):
            options = words[1 : len(words) - len(rest)]
            yield "".join(options[1:]) if options[:1] == ["-C"] and len(options) == 2 else "", False


_FOLDER = re.compile(r"[\w.-]+")
_TEMP = re.compile(r"runner\s*(?:\.\s*temp|\[\s*'temp'\s*\])", re.IGNORECASE)
_RUNNER_TEMP = re.compile(rf"\$\{{\{{\s*{_TEMP.pattern}\s*\}}\}}", re.IGNORECASE)
# Places outside the main folder. actions/checkout cannot write there, but git can.
_OUTSIDE = re.compile(r"(?:/(tmp)|\$(RUNNER_TEMP)|\$\{(RUNNER_TEMP)\}|(\.\.))/+(?=[^/])")


def _folder(path: object, by_git: bool = False) -> tuple[str, str] | None:
    """A folder beside the main folder: the place where it is, "" for the main folder, and its path there.

    None if the path is, or may be, the main folder. Only the first part of the path is always a plain name.
    """
    if not isinstance(path, str) or len(path) > _SETTING_LENGTH:
        return None
    outside = _OUTSIDE.match(path) if by_git else None
    place = outside[outside.lastindex] if outside else ""
    path = path[outside.end() :] if outside else path
    if path.startswith(("/", "~")) or ".." in path.split("/"):
        return None
    path = posixpath.normpath(path) if path else "."
    return (place, path) if path != "." and _is_plain(path.split("/")[0]) else None


def _is_plain(name: str) -> bool:
    return _FOLDER.fullmatch(name) is not None and "EXPRESSION" not in name


def _is_within(folder: tuple[str, str] | None, others: set[tuple[str, str] | None]) -> bool:
    """Whether a folder is certainly one of the others, or in one. The folder around one of them is not."""
    if folder is None:
        return False
    place, path = folder
    names = path.split("/")
    return all(map(_is_plain, names)) and any(
        (place, "/".join(names[:count])) in others for count in range(1, len(names) + 1)
    )


def own_checkouts(job: dict) -> list[int]:
    """The numbers of the steps that check out this repository, unless only for pull requests."""
    return [
        number
        for number, step in enumerate(map(table_of, _steps(job)))
        if _is_checkout(step)
        and not _ONLY_PULL_REQUESTS.fullmatch(text_of(step.get("if")).strip())
        and not is_on(step.get("continue-on-error"))
        and not _other_repository(inputs_of(step))
    ]


def _is_checkout(step: dict) -> bool:
    return text_of(step.get("uses")).split("@")[0].lower() == "actions/checkout"


def _other_repository(inputs: dict[str, object]) -> bool:
    repository = inputs.get("repository")
    return bool(repository) and not _THIS_REPOSITORY.fullmatch(text_of(repository).strip())


def _checks_out_other_code(job: dict, workflow: dict, tool_steps: list[dict]) -> bool:
    """Whether a tool of the job may see another commit, or another repository.

    Another repository in a folder of its own does not count, if no step with a tool names that folder. A step
    only for pull requests does not count, because a run for one never counts for the released commit. GitHub's
    older template for CodeQL has such a step.
    """
    folders: set[tuple[str, str] | None] = set()  # the folders of other repositories
    changed: set[tuple[str, str] | None] = set()  # the folders in which a script checks out something else
    for step in map(table_of, _steps(job)):
        if _ONLY_PULL_REQUESTS.fullmatch(text_of(step.get("if")).strip()):
            continue
        for path, is_clone in _folders_of_script(text_of(step.get("run"))):
            (folders if is_clone else changed).add(_folder(path, by_git=True))
        if not _is_checkout(step):
            continue
        inputs = inputs_of(step)
        if _other_repository(inputs):
            path = inputs.get("path")
            folders.add(_folder(without_expressions(path) if isinstance(path, str) else path))
            continue
        if inputs.get("ref") and not _THIS_COMMIT.fullmatch(text_of(inputs["ref"]).strip()):
            return True
    if not all(_is_within(folder, folders) for folder in changed):  # it may be this repository
        return True
    if not folders:
        return False
    if None in folders:
        return True
    return _may_read(folders, tool_steps, _default("working-directory", job, workflow))


# Inputs of actions that hold a path, by a part of their name.
_PATH_INPUT = re.compile(r"path|dir|root|scan-ref|args|target|inputs|package|image|sbom")


def _may_read(folders: set[tuple[str, str]], tool_steps: list[dict], default: object) -> bool:
    """Whether a step names one of these folders, the place around it, or a folder that is not known.

    `default`: the folder where scripts start.
    """
    if len(text_of(default)) > _SETTING_LENGTH:
        return True
    places = [default]
    others = []
    for step in tool_steps:
        places.append(step.get("working-directory"))
        others.append(step.get("run"))
        for name, value in inputs_of(step).items():
            (places if _PATH_INPUT.search(name) else others).append(value)
    if any("$" in text_of(place) for place in places):
        return True
    names = {"..", *(name for place, path in folders for name in (place, path.split("/")[0]))}
    if "RUNNER_TEMP" in names and any(_TEMP.search(text_of(text)) for text in others):
        return True
    return any(not names.isdisjoint(_FOLDER.findall(text_of(text))) for text in places + others)


def tools_in_workflow(workflow: dict) -> dict[str, list[tuple[int, Use]]]:
    """For each job that names a tool, by its id: the number of the step, counted from 0, and the use."""
    found = {}
    for job_id, job in workflow["jobs"].items():
        steps = [table_of(step) for step in _steps(job)]
        if not steps:
            continue
        # The settings of the job are read once and not for every step: they can be long.
        shell = _default("shell", job, workflow)
        system = text_of(job.get("runs-on"))
        # The default shell of Windows does not stop. The name of an own runner need not tell its system.
        by_default = "${{" not in system and _NOT_WINDOWS.search(system) is not None
        if shell is not None:
            by_default = _stops_at_failure(shell)
        may_fail = is_on(job.get("continue-on-error"))
        uses = []
        for number, step in enumerate(steps):
            if isinstance(step.get("run"), str):
                stops = by_default if step.get("shell") is None else _stops_at_failure(step["shell"])
                runs = stops is not None
                named = tools_in_script(step["run"], bool(stops))
            else:
                runs = True
                named = tools_in_action(step)
            if named:
                clear = runs and not may_fail and not is_on(step.get("continue-on-error"))
                uses += [(number, replace(use, clear=use.clear and clear)) for use in dict.fromkeys(named)]
        if uses:
            tool_steps = [steps[number] for number in dict.fromkeys(number for number, _ in uses)]
            if any(use.tool == "CodeQL" for _, use in uses):  # its first steps say what the last one analyzes
                tool_steps += [step for step in steps if _CODEQL_STEP.match(text_of(step.get("uses")))]
            changes = _checks_out_other_code(job, workflow, tool_steps)
            first = next(iter(own_checkouts(job)), len(steps))
            found[text_of(job_id)] = [
                (number, replace(use, other_code=use.other_code or changes or (number < first and not use.fetches)))
                for number, use in uses
            ]
    return found


# --- GitHub's record of a job ---


def _one_line(text: str) -> str:
    return " ".join(text.split())


@lru_cache(maxsize=2 * MAX_STEPS)  # the same file is compared with the record of each of its jobs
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
    job = table_of(job)
    name = text_of(job.get("name")) or job_id
    if fits(name, recorded):
        return True
    # Without an expression in the name, GitHub adds the values of the matrix: "build (linux, 3.12)".
    return "strategy" in job and "${{" not in name and recorded.startswith(f"{name} (") and recorded.endswith(")")


class JobNames:
    """The names that GitHub can give to the jobs of a file, taken apart once for all recorded jobs."""

    def __init__(self, jobs: dict) -> None:
        # The fixed parts of a name, and whether it is exact, only an expression, or neither -> keys of the jobs.
        self._patterns: dict[tuple[tuple[str, ...], str], list[object]] = {}
        self._known: dict[str, list[tuple[object, str]]] = {}
        self.size = 0  # how much work it is to compare one recorded name
        for key, value in jobs.items():
            job = table_of(value)
            name = text_of(job.get("name")) or text_of(key)
            parts = _fixed_parts(name)
            # GitHub shows an expression as it is in the file if the job was skipped.
            patterns = [((_one_line(name),), "exact")]
            if len(parts) > 1:
                patterns.append((parts, "in part" if any(parts) else "expression"))
            elif "strategy" in job:
                patterns.append(((f"{parts[0]} (", ")"), "exact"))
            if text_of(job.get("uses")):  # the jobs of the workflow that it calls: "call / build"
                patterns += [((*parts[:-1], f"{parts[-1]} / ", ""), kind) for parts, kind in patterns]
            for pattern in patterns:
                self._patterns.setdefault(pattern, []).append(key)
                self.size += len(pattern[0])

    def fitting(self, recorded: str) -> list[tuple[object, str]]:
        """The keys of the jobs that can be recorded under this name, and how each one fits."""
        text = _one_line(recorded)
        if text not in self._known:
            found: dict[object, str] = {}
            for (parts, kind), keys in self._patterns.items():
                if _parts_fit(parts, text):
                    for key in keys:
                        if found.get(key) != "exact":
                            found[key] = kind
            self._known[text] = list(found.items())
        return self._known[text]


# How often one call may compare a name that holds an expression with a recorded one. An ordinary file needs a
# few hundred comparisons. Each part of the name counts, and each 50 characters of the record.
_MAX_COMPARISONS = 50_000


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

    None unless exactly one way fits, and None if that takes too many comparisons. The steps of a job follow
    one another in the record. Before and after them stand steps of GitHub's own.
    """
    records = [_one_line(step["name"]) for step in steps]
    # The caller may have written the repository in another case than GitHub.
    own = re.compile(rf"Run ({re.escape(repo)})/", re.IGNORECASE)
    repo = next((found[1] for found in map(own.match, records) if found), repo)
    exact: dict[str, int] = {}
    for i, record in enumerate(records):
        exact[record] = exact.get(record, 0) | 1 << i
    known: dict[tuple[str, ...], int] = {}
    size = len(records) + sum(map(len, records)) // 50
    left = _MAX_COMPARISONS

    def places(step: object) -> int:
        """The records that fit a step, as the bits of a number. So all places are compared at once."""
        nonlocal left
        parts = _fixed_parts(_step_name(step, repo))
        if len(parts) == 1:
            return exact.get(parts[0], 0)
        if parts not in known:
            left -= len(parts) * size
            if left < 0:
                return 0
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
        if left < 0:
            return None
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
        use = osv_scanner(inputs.get("scan-args"))
        if use is not None:
            other_code = use.other_code or bool(inputs.get("ref") or inputs.get("download-artifact"))
            clear = use.clear and not is_on(job.get("continue-on-error"))
            found[text_of(job_id)] = replace(use, clear=clear, other_code=other_code)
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
