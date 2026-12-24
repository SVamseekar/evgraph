"""The code-analysis-ran-on-release rule.

It speaks only when the adapter recorded a code-analysis lookup.
"""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceStrength, Finding, Outcome, Reason

from evgraph_rules._release_graph import REASONING_CLASS, ReleaseGraph, finding


class CodeAnalysisRanOnReleaseRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    id = "code-analysis-ran-on-release"
    name = "Code analysis ran on the released commit"
    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        lookup = release.lookup("code-analysis")
        if lookup is None or lookup.attributes["result"] != "did-not-look":
            return []
        return [
            finding(
                self.id,
                Outcome.INCONCLUSIVE,
                "Evgraph did not look for a code analysis tool",
                [release.target, lookup],
                Reason.DID_NOT_LOOK,
            )
        ]
