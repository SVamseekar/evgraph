"""The code-analysis-ran-on-release rule.

It speaks only when the adapter recorded a code-analysis lookup whose result is
"did-not-look" or "not-allowed".
"""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceStrength, Finding, Outcome, Reason

from evgraph_rules._release_graph import REASONING_CLASS, ReleaseGraph, finding


_UNKNOWN = {
    "did-not-look": (Reason.DID_NOT_LOOK, "Evgraph did not look for a code analysis tool"),
    "not-allowed": (
        Reason.NOT_ALLOWED_TO_LOOK,
        "Code analysis: GitHub did not show evgraph the workflow runs of the released commit",
    ),
}


class CodeAnalysisRanOnReleaseRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    id = "code-analysis-ran-on-release"
    name = "Code analysis ran on the released commit"
    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        lookup = release.lookup("code-analysis")
        if lookup is None or lookup.attributes["result"] not in _UNKNOWN:
            return []
        reason, statement = _UNKNOWN[lookup.attributes["result"]]
        return [finding(self.id, Outcome.INCONCLUSIVE, statement, [release.target, lookup], reason)]
