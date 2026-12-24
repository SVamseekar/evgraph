"""The two review rules for a release.

change-reviewed-by-second-person: a person who can push, and who wrote none of
the change, approved it before the merge.
approval-covers-merged-code: such an approval is on the pull request's last commit.
"""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceNode, Finding, Outcome

from evgraph_rules._release_graph import (
    REASONING_CLASS,
    ReleaseGraph,
    finding,
    is_author,
    names,
    parse_time,
    pull_name,
    without_merge_authors,
)


class ChangeReviewedBySecondPersonRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    id = "change-reviewed-by-second-person"
    name = "Change was approved by a second person"
    reasoning_class = REASONING_CLASS

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        return [self._judge(release, pull) for pull in release.pull_requests()]

    def _judge(self, release: ReleaseGraph, pull: EvidenceNode) -> Finding:
        approvals = release.counting_approvals(pull)
        uninvolved = without_merge_authors(pull, approvals)
        if uninvolved and not pull.attributes["has_unknown_author"]:
            return finding(
                self.id,
                Outcome.EXPECTATION_MET,
                f"{pull_name(pull)}: approved before merge by {names(uninvolved)}",
                [pull, *uninvolved],
            )
        if approvals and not uninvolved:
            return finding(
                self.id,
                Outcome.INCONCLUSIVE,
                f"{pull_name(pull)}: approved before merge by {names(approvals)}, who also made a merge commit in "
                "it, and a merge commit can hold changes of its own",
                [pull, *approvals],
            )
        if approvals:
            return finding(
                self.id,
                Outcome.INCONCLUSIVE,
                f"{pull_name(pull)}: approved before merge by {names(approvals)}, but GitHub cannot link every "
                "author to an account, so this may not be a second person",
                [pull, *approvals],
            )
        gone = [
            r
            for r in release.reviews_before_merge(pull)
            if r.attributes["reviewer"] is None and r.attributes["state"] == "APPROVED"
        ]
        if gone:
            return finding(
                self.id,
                Outcome.INCONCLUSIVE,
                f"{pull_name(pull)}: approved before merge by an account that no longer exists, so this may not "
                "be a second person",
                [pull, *gone],
            )
        notes, cited = self._why_not(release, pull)
        statement = "; ".join([f"{pull_name(pull)}: no approval before merge from a second person who can push", *notes])
        return finding(self.id, Outcome.EXPECTATION_NOT_MET, statement, [pull, *cited])

    def _why_not(self, release: ReleaseGraph, pull: EvidenceNode) -> tuple[list[str], list[EvidenceNode]]:
        """What GitHub did record, so a reader sees why it does not count."""
        notes, cited = [], []
        for review in release.decisions(pull):
            who, state = review.attributes["reviewer"], review.attributes["state"]
            if state == "DISMISSED":
                note = f"a review by {who} was dismissed"
            elif state == "CHANGES_REQUESTED":
                note = f"{who} requested changes"
            elif review.attributes["is_bot"]:
                note = f"{who} approved but is a bot"
            elif is_author(pull, who):
                note = f"{who} approved but is listed as an author"
            else:
                note = f"{who} approved but has no push access now"
            notes.append(note)
            cited.append(review)
        merged_at = parse_time(pull.attributes["merged_at"])
        for review in release.linked(pull.id, "REVIEWED_BY"):
            late = parse_time(review.attributes["submitted_at"]) > merged_at
            if late and review.attributes["state"] == "APPROVED":
                notes.append(f"{review.attributes['reviewer'] or 'a deleted account'} approved after the merge")
                cited.append(review)
        merged_by = pull.attributes["merged_by"]
        if merged_by is not None and not is_author(pull, merged_by):
            notes.append(f"merged by {merged_by}, which is not an approval")
        return notes, cited


class ApprovalCoversMergedCodeRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    id = "approval-covers-merged-code"
    name = "Approval covers the merged code"
    reasoning_class = REASONING_CLASS

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        found = []
        for pull in release.pull_requests():
            approvals = release.counting_approvals(pull)
            if not approvals:
                continue
            uninvolved = without_merge_authors(pull, approvals)
            approvals = uninvolved or approvals
            on_last = [r for r in approvals if r.attributes["commit_sha"] == pull.attributes["head_sha"]]
            if on_last and not uninvolved:
                outcome = Outcome.INCONCLUSIVE
                detail = f"its last commit was approved by {names(on_last)}, who also made a merge commit in it"
            elif on_last:
                outcome, detail = Outcome.EXPECTATION_MET, f"its last commit was approved by {names(on_last)}"
            elif any(r.attributes["commit_sha"] is None for r in approvals):
                outcome, detail = Outcome.INCONCLUSIVE, "GitHub no longer shows which commit was approved"
            else:
                outcome, detail = Outcome.EXPECTATION_NOT_MET, "its last commit is not the one that was approved"
            found.append(finding(self.id, outcome, f"{pull_name(pull)}: {detail}", [pull, *(on_last or approvals)]))
        return found
