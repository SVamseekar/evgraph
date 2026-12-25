"""Whether the change that gave a threat model its released text was approved.

The adapter links a threat model by TEXT_LAST_CHANGED_IN to the commit that last altered its text, when
it could tell. That commit is not one of the changes of the release.
"""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceLevel, EvidenceNode, EvidenceStrength, Finding, Outcome, Reason

from evgraph_rules._release_graph import ReleaseGraph, finding, on_last_commit, without_merge_authors
from evgraph_rules.release_documents import ThreatModelFoundRule
from evgraph_rules.release_reviews import judge_approval

# How many changes to a file the adapter compares at most.
_CHANGES_COMPARED = 30


def _why_unknown(looked: int | None) -> str:
    """Why no change is known. `looked` is how many changes were compared, and 0 if none was looked for."""
    if looked == 0:
        return "evgraph looks for the review of three threat models only"
    if looked is not None and looked >= _CHANGES_COMPARED:
        return f"its text did not change in the last {looked} changes to the file, and evgraph did not look further back"
    return "evgraph could not tell which change last altered its text"


def _which_commit(release: ReleaseGraph, pull: EvidenceNode) -> str:
    """What to add to an approval that is not known to be on the pull request's last commit."""
    approvals = without_merge_authors(pull, release.counting_approvals(pull))  # those the statement names
    if on_last_commit(pull, approvals):
        return ""
    unshown = sum(r.attributes["commit_sha"] is None for r in approvals)
    one = len(approvals) == 1
    if not unshown:
        given = "that approval was given on an earlier commit" if one else "those approvals were given on earlier commits"
        return f"; {given} of the pull request"
    if one:
        which = "commit it was"
    elif unshown == len(approvals):
        which = "commits they were"
    else:
        which = "commit each of them was"
    return f"; GitHub does not show on which {which} given"


class DesignDocumentChangeReviewedRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    id = "design-document-change-reviewed"
    name = "Change to a threat model was approved"
    reasoning_class = EvidenceLevel.HEURISTIC
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        listing = release.lookup("files")
        if listing is None:
            return []
        found = [f for f in release.files(ThreatModelFoundRule.kind) if f.attributes["state"] == "found"]
        if not found:
            return [self._without_threat_model(graph)]
        return [self._judge(release, listing, file) for file in found]

    def _finding(
        self, outcome: Outcome, statement: str, cited: list[EvidenceNode], reason: Reason | None = None
    ) -> Finding:
        return finding(self.id, outcome, statement, cited, reason, self.reasoning_class)

    def _without_threat_model(self, graph: EvidenceGraph) -> Finding:
        """The answer rests on the same evidence as the one that no threat model was found."""
        absent = ThreatModelFoundRule().evaluate(graph)[0]
        nodes = {n.id: n for n in graph.nodes}
        if absent.outcome is Outcome.INCONCLUSIVE:
            statement = "Could not tell whether there is a threat model, so no review of one was looked for"
        else:
            statement = (
                "No threat model with content of its own was found in the places evgraph searches, "
                "so no review of one was looked for"
            )
        return self._finding(absent.outcome, statement, [nodes[i] for i in absent.cited_node_ids], absent.reason)

    def _judge(self, release: ReleaseGraph, listing: EvidenceNode, file: EvidenceNode) -> Finding:
        where = release.file_name(file, heading=False)
        commit = next(iter(release.linked(file.id, "TEXT_LAST_CHANGED_IN")), None)
        if commit is None:
            why = _why_unknown(file.attributes.get("changes_looked_at"))
            statement = f"Threat model in {where}: {why}"
            return self._finding(Outcome.INCONCLUSIVE, statement, [file, release.target, listing], Reason.DID_NOT_LOOK)
        pull = next(iter(release.linked(commit.id, "MERGED_THROUGH")), None)
        if pull is None:
            statement = (
                f"Commit {commit.attributes['sha'][:7]} gave the threat model in {where} its released text, and GitHub "
                "shows no pull request for it merged before the release"
            )
            cited = release.with_lookup([file, commit], "reviews")
            return self._finding(Outcome.EXPECTATION_NOT_MET, statement, cited, Reason.NOT_THERE)
        outcome, judged, cited, reason = judge_approval(release, pull)
        statement = f"Released text of the threat model in {where} came with {judged[0].lower()}{judged[1:]}"
        if outcome is Outcome.EXPECTATION_MET:
            statement += _which_commit(release, pull)
        return self._finding(outcome, statement, [file, *cited], reason)
