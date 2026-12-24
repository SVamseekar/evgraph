"""The release-history-continuous rule: the previous release is an ancestor of this one."""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceStrength, Finding, Outcome, Reason

from evgraph_rules._release_graph import REASONING_CLASS, ReleaseGraph, finding


class ReleaseHistoryContinuousRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    id = "release-history-continuous"
    name = "Release history is continuous"
    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        if release.target is None:
            return []
        new = release.target.attributes["tag"]
        previous = release.previous()
        if previous is None:
            # No lookup records this comparison, so the finding cites only the release.
            return [
                finding(
                    self.id,
                    Outcome.INCONCLUSIVE,
                    f"{new} was not compared with an earlier release",
                    [release.target],
                    Reason.DID_NOT_LOOK,
                )
            ]

        old = previous.attributes["tag"]
        status = release.target.attributes.get("compare_status")
        if status not in ("ahead", "identical", "behind", "diverged"):
            return [
                finding(
                    self.id,
                    Outcome.INCONCLUSIVE,
                    f"GitHub gave no known result for comparing {new} with {old}",
                    [release.target, previous],
                )
            ]
        if status in ("ahead", "identical"):
            return [
                finding(self.id, Outcome.EXPECTATION_MET, f"{old} is part of {new}'s history", [release.target, previous])
            ]
        rewritten = release.rewritten_commits()
        if status == "behind":
            detail = f"{new} is an earlier point in {old}'s history"
        elif rewritten:
            count = "1 commit matches" if len(rewritten) == 1 else f"{len(rewritten)} commits match"
            detail = f"{count} {old} commits by content (likely rewritten)"
        else:
            # Maintenance branches diverge in normal use, so this claims no rewrite.
            detail = "the releases are on separate lines of history"
        return [
            finding(
                self.id,
                Outcome.EXPECTATION_NOT_MET,
                f"{old} is not part of {new}'s history; {detail}",
                [release.target, previous, *rewritten],
            )
        ]
