from __future__ import annotations

from enum import IntEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from evgraph_core.rule import Rule


class EvidenceStrength(IntEnum):
    """How the evidence behind a rule is known. Ordered strongest to weakest, as EvidenceLevel is."""

    RECORDED_BY_PLATFORM = 0
    CROSS_CHECKED = 1
    FOUND_ONLY = 2


def weakest(*strengths: EvidenceStrength) -> EvidenceStrength:
    """The weakest (highest-ordinal) strength among the given strengths."""
    if not strengths:
        raise ValueError("weakest requires at least one EvidenceStrength")
    return max(strengths)


def rule_strength(rule: Rule) -> EvidenceStrength | None:
    """The optional `evidence_strength` of a rule, or None when the rule does not state one."""
    strength = getattr(rule, "evidence_strength", None)
    if strength is None or isinstance(strength, EvidenceStrength):
        return strength
    raise TypeError(
        f"rule {rule.id!r}: evidence_strength must be an EvidenceStrength, got {strength!r}"
    )
