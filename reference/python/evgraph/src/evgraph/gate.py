from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Union

from evgraph_core import Finding, Outcome

from evgraph.report import Report

ReportOrFindings = Union[Report, Iterable[Finding]]


@dataclass(frozen=True)
class GateResult:
    should_fail: bool
    reasons: tuple[str, ...]


def evaluate_gate(
    report_or_findings: ReportOrFindings,
    *,
    fail_on_inconclusive: bool = False,
    ignore: frozenset[str] = frozenset(),
) -> GateResult:
    """Decides whether a pipeline should fail. `ignore` names rules left out of the decision."""
    findings = (
        list(report_or_findings.findings)
        if isinstance(report_or_findings, Report)
        else list(report_or_findings)
    )
    if not findings:
        # An empty report means no rule evaluated any evidence (empty input, or no rule pack
        # installed). That is not a clean result, so the gate fails closed.
        return GateResult(
            should_fail=True,
            reasons=("No findings: no rule evaluated any evidence, so there is nothing to pass.",),
        )
    findings = [f for f in findings if f.rule_id not in ignore]
    if not findings:
        return GateResult(
            should_fail=True,
            reasons=("Every finding was ignored, so there is nothing to pass.",),
        )
    reasons: list[str] = []
    for f in findings:
        if f.outcome is Outcome.EXPECTATION_NOT_MET:
            reasons.append(f"{f.rule_id}: {f.outcome.value}: {f.statement}")
        elif fail_on_inconclusive and f.outcome is Outcome.INCONCLUSIVE:
            reasons.append(f"{f.rule_id}: {f.outcome.value}: {f.statement}")
    return GateResult(should_fail=bool(reasons), reasons=tuple(reasons))
