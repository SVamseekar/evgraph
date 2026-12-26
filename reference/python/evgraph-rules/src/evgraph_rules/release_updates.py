"""Rules about pull requests of the release in which a bot updated components, workflows or actions.

Each rule speaks only when the adapter recorded its lookup. What a pull request updates is judged by the names
of its files. Evgraph does not know every such name, nor updates by a person or by a bot under another account,
so an update that it did not recognize is never "not met".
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
    words: str  # how a statement names that kind
    known_by: str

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
            what = f"1 merged pull request by {bots} updates {self.words}, by the names of its files"
        else:
            what = f"{len(updates)} merged pull requests by {bots} update {self.words}, by the names of their files"
        return met(f"{what}: {_numbers(updates)}")

    def _none(self, unseen: list[EvidenceNode]) -> Answer:
        statement = (
            "Evgraph recognized no merged pull request of this release by Dependabot or Renovate that updates "
            f"{self.words}. It knows the bots by their accounts and {self.words} by {self.known_by}, "
            "and does not recognize updates made in other ways"
        )
        if unseen:
            statement += f". It did not see all files of {_numbers(unseen)}"
        return did_not_look(statement)


class DependencyUpdateMergedRule(_UpdateRule):
    """A pull request of the release by Dependabot or Renovate changed a file that names components.

    It does not show that anyone evaluated the new versions, or that all components are up to date.
    """

    id = "dependency-update-merged"
    name = "Component update merged"
    kind = words = "components"
    known_by = "common file names"


class BuildToolUpdateMergedRule(_UpdateRule):
    """A pull request of the release by Dependabot or Renovate changed a workflow or an action.

    It does not show that the tools it uses are secure, or that all of them are up to date.
    """

    id = "build-tool-update-merged"
    name = "Workflow or action update merged"
    kind = "workflows"  # which holds actions too
    words = "workflows or actions"
    known_by = "their file names"
