"""The change-has-pull-request rule: every change came in through a merged pull request.

A change is one pull request, or one commit without a pull request. Commits
whose content was already in the previous release are not changes.
"""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceStrength, Finding, Outcome, Reason

from evgraph_rules._release_graph import (
    REASONING_CLASS,
    ReleaseGraph,
    commit_name,
    finding,
    no_changes_finding,
    pull_name,
)


class ChangeHasPullRequestRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    id = "change-has-pull-request"
    name = "Change has a pull request"
    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        if release.target is None:
            return []
        if not release.has_changes():
            return [no_changes_finding(self.id, release, "changes")]
        found = [
            finding(self.id, Outcome.EXPECTATION_MET, f"{pull_name(pull)}: merged before the release", [pull])
            for pull in release.pull_requests()
        ]
        for commit in release.direct_commits():
            found.append(
                finding(
                    self.id,
                    Outcome.EXPECTATION_NOT_MET,
                    f"{commit_name(commit)}: no pull request linked by GitHub and merged before the release",
                    release.with_lookup([commit], "changes"),
                    Reason.NOT_THERE,
                )
            )
        return found
