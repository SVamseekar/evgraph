"""Rules about pull requests of the release in which a bot updated components or workflows.

Each rule speaks only when the adapter recorded its lookup. What a pull request updates is judged by the names
of its files. Updates by a person or another bot are not recognized, so their absence is never "not met".
"""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceNode, EvidenceStrength, Finding

from evgraph_rules._release_graph import (
    REASONING_CLASS,
    Answer,
    ReleaseGraph,
    did_not_look,
    finding,
    listed,
    met,
)


def _numbers(pulls: list[EvidenceNode]) -> str:
    return listed([f"#{pull.attributes['number']}" for pull in pulls])


class _UpdateRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation.

    The base of the rules about updates by Dependabot or Renovate.
    """

    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM
    id: str
    kind: str  # one of the "update_kinds" of a pull request

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        lookup = release.lookup("updates")
        if lookup is None:
            return []
        pulls = sorted(release.pull_requests(), key=lambda pull: pull.attributes["number"])
        updates = [pull for pull in pulls if self.kind in pull.attributes.get("update_kinds", ())]
        unseen = [pull for pull in pulls if pull.attributes.get("update_files_incomplete")]
        outcome, statement, reason = self._merged(updates) if updates else self._none(unseen)
        cited = updates or unseen or [lookup]
        return [finding(self.id, outcome, statement, [release.target, *cited], reason)]

    def _merged(self, updates: list[EvidenceNode]) -> Answer:
        bots = " and ".join(sorted({pull.attributes["update_by"] for pull in updates}))
        if len(updates) == 1:
            what = f"1 merged pull request by {bots} updates {self.kind}, by the names of its files"
        else:
            what = f"{len(updates)} merged pull requests by {bots} update {self.kind}, by the names of their files"
        return met(f"{what}: {_numbers(updates)}")

    def _none(self, unseen: list[EvidenceNode]) -> Answer:
        files = "the files that evgraph saw" if unseen else "its files"
        statement = (
            f"No merged pull request of this release by Dependabot or Renovate updates {self.kind}, by the names "
            f"of {files}. Evgraph does not recognize updates made in other ways"
        )
        if unseen:
            statement += f". Evgraph did not see all files of {_numbers(unseen)}"
        return did_not_look(statement)


class DependencyUpdateMergedRule(_UpdateRule):
    """A pull request of the release by Dependabot or Renovate changed a file that names components.

    It does not show that anyone evaluated the new versions, or that all components are up to date.
    """

    id = "dependency-update-merged"
    name = "Component update merged"
    kind = "components"


class BuildToolUpdateMergedRule(_UpdateRule):
    """A pull request of the release by Dependabot or Renovate changed a workflow or an action.

    It does not show that the tools it uses are secure, or that all of them are up to date.
    """

    id = "build-tool-update-merged"
    name = "Workflow update merged"
    kind = "workflows"
