"""Plain text for a terminal: what was found about a release, by the tasks of a framework.

Every statement comes from a finding, or from the pack where it says what the evidence does not show.
Nothing here judges the release: there is no score, and a task without evidence says why.
"""

from __future__ import annotations

import textwrap
from typing import Iterable

from evgraph._text import one_line
from evgraph.framework import FrameworkResult, RuleResult, TaskResult
from evgraph.packs.model import Pack
from evgraph.reporters.text_reporter import WIDTH, heading
from evgraph_core import EvidenceGraph, EvidenceNode, EvidenceStrength, Finding, Reason

_STRENGTHS = {
    EvidenceStrength.RECORDED_BY_PLATFORM: "Recorded by GitHub",
    EvidenceStrength.CROSS_CHECKED: "Found and cross-checked",
    EvidenceStrength.FOUND_ONLY: "Found only",
}
_REASONS = {
    Reason.NOT_THERE: "not there",
    Reason.NOT_ALLOWED_TO_LOOK: "not allowed to look",
    Reason.DID_NOT_LOOK: "did not look",
    Reason.MAY_BE_DELETED: "GitHub no longer has it, or may not",
}
_MAX_NAMED = 5
_AS_OF_TODAY = " (as of today, not at the release)"
_INDENT = "  "
# Lines continue below the first word after the task numbers, unless the numbers pass this column.
_LAST_NUMBER_COLUMN = 40


class _Cited:
    """What findings cite in a graph: how each pull request and commit is named, and what is of today."""

    def __init__(self, graph: EvidenceGraph) -> None:
        # Pull requests by number, then commits in the order of the graph.
        pulls = sorted((n for n in graph.nodes if n.type == "PullRequest"), key=lambda n: n.attributes["number"])
        commits = [n for n in graph.nodes if n.type == "Commit"]
        self._names = {n.id: self._name(n) for n in [*pulls, *commits]}
        self._places = {node_id: place for place, node_id in enumerate(self._names)}
        self._of_today = {n.id for n in graph.nodes if n.attributes.get("as_of") == "scan"}

    @staticmethod
    def _name(node: EvidenceNode) -> str:
        return f"#{node.attributes['number']}" if node.type == "PullRequest" else node.attributes["sha"][:7]

    def is_about_one(self, finding: Finding) -> bool:
        """A finding cites what it is about first."""
        return finding.cited_node_ids[0] in self._names

    def statement(self, finding: Finding) -> str:
        """The statement of a finding as a sentence, marked if it rests on what was read today."""
        if self._of_today.isdisjoint(finding.cited_node_ids):
            return _sentence(finding.statement)
        return _sentence(one_line(finding.statement).rstrip(".") + _AS_OF_TODAY)

    def among(self, findings: Iterable[Finding]) -> list[str]:
        """The names of the changes these findings are about."""
        ids = [f.cited_node_ids[0] for f in findings if self.is_about_one(f)]
        return [self._names[node_id] for node_id in sorted(ids, key=self._places.__getitem__)]


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _listed(names: list[str]) -> str:
    more = len(names) - _MAX_NAMED
    return ", ".join(names[:_MAX_NAMED]) + (f" and {more} more" if more > 0 else "")


def _sentence(text: str) -> str:
    text = one_line(text)
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _approvals(met: list[str], not_met: list[str], unknown: list[str]) -> str:
    """The sentences for change-reviewed-by-second-person. Unknown changes are never called unapproved."""
    total = len(met) + len(not_met) + len(unknown)
    changes = _count(total, "change")
    if not met and not not_met:
        which = f"the {changes}" if total == 1 else f"any of {changes}"
        return f"Could not tell for {which} whether a second person approved: {_listed(unknown)}."

    who = "second person who can push"
    if met:
        text = f"A {who} approved {len(met)} of {changes} before merge."
        if not_met:
            text += f" No such approval: {_listed(not_met)}."
    elif unknown:
        text = f"For {len(not_met)} of {changes}, no {who} approved before merge: {_listed(not_met)}."
    else:
        which = f"the {changes}" if total == 1 else f"any of {changes}"
        text = f"No {who} approved {which} before merge: {_listed(not_met)}."
    return text + _could_not_tell(unknown)


def _numbers(rule_name: str, met: list[str], not_met: list[str], unknown: list[str]) -> str:
    """The sentences for any other rule about changes. Unknown changes are not counted as answered."""
    answered = len(met) + len(not_met)
    if not answered:
        which = "the 1 change" if len(unknown) == 1 else f"any of {len(unknown)} changes"
        return f"{rule_name}: could not tell for {which}: {_listed(unknown)}."
    text = f"{rule_name}: met for {len(met)} of {_count(answered, 'change')} it gave an answer for."
    if not_met:
        text += f" Not met: {_listed(not_met)}."
    return text + _could_not_tell(unknown)


def _could_not_tell(unknown: list[str]) -> str:
    return f" Could not tell for {len(unknown)}: {_listed(unknown)}." if unknown else ""


def _rule_text(result: RuleResult, cited: _Cited) -> str:
    """What one linked rule says about the release."""
    if result.is_silent:
        text = f"{result.rule_name}: this check gave no answer."
    else:
        met, not_met, unknown = (cited.among(found) for found in (result.met, result.not_met, result.unknown))
        parts = []
        if met or not_met or unknown:
            if result.link.rule_id == "change-reviewed-by-second-person":
                parts.append(_approvals(met, not_met, unknown))
            else:
                parts.append(_numbers(result.rule_name, met, not_met, unknown))
        parts += [cited.statement(f) for f in result.findings if not cited.is_about_one(f)]
        text = " ".join(dict.fromkeys(parts))
    return one_line(text if result.link.counts else f"Related: {text}")


def _repeats_approvals(result: RuleResult, task: TaskResult, cited: _Cited) -> bool:
    """Whether a related approval-covers-merged-code only says that no change was approved.

    change-reviewed-by-second-person in the same task has then already said so, change by change.
    """
    return (
        result.link.rule_id == "approval-covers-merged-code"
        and not result.link.counts
        and not result.is_silent
        and not any(cited.is_about_one(finding) for finding in result.findings)
        and any(each.link.rule_id == "change-reviewed-by-second-person" for each in task.results)
    )


def _entry(task_ids: list[str], texts: list[str]) -> list[str]:
    """The task numbers, and each text on lines of its own beside them."""
    numbers = _INDENT + one_line(", ".join(task_ids))
    indent = " " * (len(numbers) + 2) if len(numbers) <= _LAST_NUMBER_COLUMN else _INDENT * 2
    lines = _wrap(f"{numbers}  {texts[0]}", indent)
    for text in texts[1:]:
        lines += _wrap(indent + text, indent)
    return lines


def _wrap(text: str, indent: str) -> list[str]:
    return textwrap.wrap(
        text, WIDTH, subsequent_indent=indent, break_long_words=False, break_on_hyphens=False
    )


def _task_lines(result: TaskResult, cited: _Cited) -> list[str]:
    in_order = sorted(result.results, key=lambda each: not each.link.counts)
    texts = [_rule_text(each, cited) for each in in_order if not _repeats_approvals(each, result, cited)]
    if result.strength is not None:
        does_not_show = one_line(result.task.does_not_show or "").rstrip(".")
        limit = f" Does not show {does_not_show}." if does_not_show else ""
        texts.append(f"{_STRENGTHS[result.strength]}.{limit}")
    elif result.reasons:
        texts.append(f"Reason: {'; '.join(_REASONS[reason] for reason in result.reasons)}.")
    # Several rules can say the same, for example that the release has no changes.
    return _entry([result.task.id], list(dict.fromkeys(texts)))


def _has_record(result: TaskResult) -> bool:
    """Whether a record was read that speaks to the task. A finding that lacks its evidence has a reason."""
    return any(finding.reason is None for each in result.results if each.link.counts for finding in each.findings)


def _question_lines(results: list[TaskResult], cited: _Cited) -> list[str]:
    """Tasks with evidence, tasks whose records speak against them or leave them open, then the others.

    Tasks no rule speaks to come last, in one entry.
    """
    with_evidence = [each for each in results if each.strength is not None]
    with_record = [each for each in results if each.strength is None and _has_record(each)]
    without = [each for each in results if each.strength is None and not _has_record(each)]
    lines = [line for each in [*with_evidence, *with_record] for line in _task_lines(each, cited)]
    if without:
        lines.append(f"{_INDENT}Not visible from here:")
        lines += [line for each in without if each.results for line in _task_lines(each, cited)]
        unchecked = [each.task.id for each in without if not each.results]
        if unchecked:
            lines += _entry(unchecked, ["Did not look: evgraph does not check this yet."])
    return lines


def _pack_line(pack: Pack) -> str:
    reviewed = sum(task.is_reviewed for task in pack.tasks)
    if reviewed:
        review = f"An expert reviewed the mapping of {reviewed} of {_count(len(pack.tasks), 'task')}."
    else:
        review = "The mapping was not reviewed by an expert."
    return one_line(f"{pack.name} {pack.version}. {review}")


def _missing_permission_lines(graph: EvidenceGraph) -> list[str]:
    """One sentence that names each permission that GitHub said the token lacks, or no lines."""
    lookups = (node for node in graph.nodes if node.type == "Lookup")
    names = sorted({one_line(node.attributes["missing_permission"]) for node in lookups
                    if "missing_permission" in node.attributes})
    if not names:
        return []
    noun, them = ("permission", "it") if len(names) == 1 else ("permissions", "them")
    # A permission has a space in it. A no-break space keeps it on one line while the text is wrapped.
    listed = ", ".join(f"`{name}`".replace(" ", "\xa0") for name in names)
    lines = _wrap(f"Missing {noun}: {listed}. GitHub did not show evgraph what needs {them}.", "")
    return [line.replace("\xa0", " ") for line in lines]


def to_framework_text(graph: EvidenceGraph, result: FrameworkResult) -> str:
    """Renders the tasks of a framework as plain text, under the questions of its pack."""
    cited = _Cited(graph)
    out = [*heading(graph), _pack_line(result.pack), *_missing_permission_lines(graph)]
    visible = [each for each in result.tasks if each.task.strongest is not None]
    for question in result.pack.questions:
        asked = [each for each in visible if each.task.question_id == question.id]
        if asked:
            asked.sort(key=lambda each: each.task.position)
            out += ["", one_line(question.text), *_question_lines(asked, cited)]
    unseen = [each.task.id for each in result.tasks if each.task.strongest is None]
    if unseen:
        out += ["", f"Cannot be seen in a repository: {_count(len(unseen), 'task')}"]
        out += _wrap(_INDENT + one_line(", ".join(unseen)), _INDENT)
    out += ["", "This reports what evgraph could see. It is not a compliance verdict."]
    return "\n".join(out)
