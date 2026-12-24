from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from evgraph_core.evidence_level import EvidenceLevel
from evgraph_core.graph import EvidenceEdge


class Outcome(Enum):
    """RES §4.2. Expresses agreement with a rule's own expectation, never a compliance verdict."""

    EXPECTATION_MET = "EXPECTATION_MET"
    EXPECTATION_NOT_MET = "EXPECTATION_NOT_MET"
    INCONCLUSIVE = "INCONCLUSIVE"


class Reason(Enum):
    """Why a finding could not rest on the evidence it looked for."""

    NOT_THERE = "NOT_THERE"
    NOT_ALLOWED_TO_LOOK = "NOT_ALLOWED_TO_LOOK"
    DID_NOT_LOOK = "DID_NOT_LOOK"
    MAY_BE_DELETED = "MAY_BE_DELETED"


@dataclass(frozen=True)
class Finding:
    """RES §4.1.

    `level` must be constructed via `evgraph_core.compute_finding_level` (RES §4.3) —
    never assigned directly by a rule author.
    """

    id: str
    rule_id: str
    level: EvidenceLevel
    outcome: Outcome
    statement: str
    cited_node_ids: tuple[str, ...]
    trace: tuple[EvidenceEdge, ...] = field(default_factory=tuple)
    reason: Reason | None = None

    def __post_init__(self) -> None:
        if not self.cited_node_ids:
            raise ValueError("Finding.cited_node_ids must be non-empty (RES §4.1)")
        if len(self.cited_node_ids) != len(set(self.cited_node_ids)):
            raise ValueError("Finding.cited_node_ids must contain unique node ids (RES §4.1)")
