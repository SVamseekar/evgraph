"""Puts the findings of rules under the tasks of a framework pack."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from evgraph_core import EvidenceStrength, Finding, Outcome, Reason, Rule, rule_strength, weakest

from evgraph.packs.model import Pack, RuleLink, Task


@dataclass(frozen=True)
class RuleResult:
    """What one linked rule found for one task. `strength` is the weaker of the link's and the rule's."""

    link: RuleLink
    rule_name: str
    strength: EvidenceStrength
    findings: tuple[Finding, ...]

    def _with(self, outcome: Outcome) -> tuple[Finding, ...]:
        return tuple(finding for finding in self.findings if finding.outcome is outcome)

    @property
    def met(self) -> tuple[Finding, ...]:
        return self._with(Outcome.EXPECTATION_MET)

    @property
    def not_met(self) -> tuple[Finding, ...]:
        return self._with(Outcome.EXPECTATION_NOT_MET)

    @property
    def unknown(self) -> tuple[Finding, ...]:
        return self._with(Outcome.INCONCLUSIVE)

    @property
    def is_silent(self) -> bool:
        """Whether the rule said nothing at all."""
        return not self.findings


@dataclass(frozen=True)
class TaskResult:
    """One task. `strength` is None without evidence, and only then may `reasons` say why."""

    task: Task
    results: tuple[RuleResult, ...]
    strength: EvidenceStrength | None
    reasons: tuple[Reason, ...]


@dataclass(frozen=True)
class FrameworkResult:
    """The tasks of a pack, in the pack's order."""

    pack: Pack
    tasks: tuple[TaskResult, ...]


def group_findings(pack: Pack, rules: Iterable[Rule], findings: Iterable[Finding]) -> FrameworkResult:
    """Every linked rule must be in `rules` and state a strength, as `check_rules` makes sure."""
    by_id = {rule.id: rule for rule in rules}
    by_rule: dict[str, list[Finding]] = {}
    for finding in sorted(findings, key=lambda finding: (finding.rule_id, finding.id)):
        by_rule.setdefault(finding.rule_id, []).append(finding)
    return FrameworkResult(pack, tuple(_task_result(task, by_id, by_rule) for task in pack.tasks))


def _task_result(task: Task, rules: dict[str, Rule], findings: dict[str, list[Finding]]) -> TaskResult:
    results = tuple(
        _rule_result(link, rules[link.rule_id], findings.get(link.rule_id, [])) for link in task.rules
    )
    # A task that cannot be seen (`strongest` is None) has neither a strength nor a reason.
    if task.strongest is None:
        return TaskResult(task, results, None, ())
    counting = [result for result in results if result.link.counts]
    met = [result.strength for result in counting if result.met]
    if met:
        # The strongest has the lowest number. The task may not be seen that well.
        return TaskResult(task, results, weakest(min(met), task.strongest), ())
    if not results:
        return TaskResult(task, results, None, (Reason.DID_NOT_LOOK,))
    found = {finding.reason for result in counting for finding in result.findings}
    return TaskResult(task, results, None, tuple(reason for reason in Reason if reason in found))


def _rule_result(link: RuleLink, rule: Rule, findings: list[Finding]) -> RuleResult:
    strength = rule_strength(rule)
    if link.strength is not None:
        strength = weakest(strength, link.strength)
    return RuleResult(link, rule.name, strength, tuple(findings))
