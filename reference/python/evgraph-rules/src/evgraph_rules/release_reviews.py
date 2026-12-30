"""The two review rules for a release.

change-reviewed-by-second-person: a person who can push, and who wrote none of
the change, approved it before the merge.
approval-covers-merged-code: such an approval is on the pull request's last commit.
"""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceNode, EvidenceStrength, Finding, Outcome, Reason

from evgraph_rules._release_graph import (
    REASONING_CLASS,
    ReleaseGraph,
    commit_name,
    finding,
    is_author,
    names,
    no_changes_finding,
    nothing_there_finding,
    on_last_commit,
    parse_time,
    pull_name,
    without_merge_authors,
)


class ChangeReviewedBySecondPersonRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    id = "change-reviewed-by-second-person"
    name = "Change was approved by a second person"
    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        if release.target is None:
            return []
        if not release.has_changes():
            return [no_changes_finding(self.id, release, "reviews")]
        return [
            *(self._judge(release, pull) for pull in release.pull_requests()),
            *(self._without_pull_request(release, commit) for commit in release.direct_commits()),
        ]

    def _without_pull_request(self, release: ReleaseGraph, commit: EvidenceNode) -> Finding:
        return finding(
            self.id,
            Outcome.EXPECTATION_NOT_MET,
            f"{commit_name(commit)}: no pull request linked by GitHub and merged before the release, "
            "so no approval can be counted",
            release.with_lookup([commit], "reviews"),
            Reason.NOT_THERE,
        )

    def _judge(self, release: ReleaseGraph, pull: EvidenceNode) -> Finding:
        outcome, statement, cited, reason = judge_approval(release, pull)
        return finding(self.id, outcome, statement, cited, reason)


def judge_approval(
    release: ReleaseGraph, pull: EvidenceNode
) -> tuple[Outcome, str, list[EvidenceNode], Reason | None]:
    """Whether a second person approved the pull request before the merge: outcome, statement, cited, reason."""
    approvals = release.counting_approvals(pull)
    uninvolved = without_merge_authors(pull, approvals)
    if uninvolved and not pull.attributes["has_unknown_author"]:
        statement = f"{pull_name(pull)}: approved before merge by {names(uninvolved)}"
        return Outcome.EXPECTATION_MET, statement, [pull, *uninvolved], None
    if approvals and not uninvolved:
        statement = (
            f"{pull_name(pull)}: approved before merge by {names(approvals)}, who also made a merge commit in "
            "it, and a merge commit can hold changes of its own"
        )
        return Outcome.INCONCLUSIVE, statement, [pull, *approvals], None
    if approvals:
        statement = (
            f"{pull_name(pull)}: approved before merge by {names(approvals)}, but GitHub cannot link every "
            "author to an account, so this may not be a second person"
        )
        return Outcome.INCONCLUSIVE, statement, [pull, *approvals], None
    gone = release.approvals_by_deleted_accounts(pull)
    if gone:
        statement = (
            f"{pull_name(pull)}: approved before merge by an account that no longer exists, so this may not "
            "be a second person"
        )
        return Outcome.INCONCLUSIVE, statement, [pull, *gone], None
    notes, cited = _why_not(release, pull)
    statement = "; ".join([f"{pull_name(pull)}: no approval before merge from a second person who can push", *notes])
    return Outcome.EXPECTATION_NOT_MET, statement, release.with_lookup([pull, *cited], "reviews"), Reason.NOT_THERE


def open_approvals(release: ReleaseGraph, pull: EvidenceNode) -> list[EvidenceNode]:
    """The approvals for which it is open whether they count. judge_approval names them only if no other one counts."""
    approvals = release.counting_approvals(pull)
    certain = without_merge_authors(pull, approvals)
    return [*(each for each in approvals if each not in certain), *release.approvals_by_deleted_accounts(pull)]


def _why_not(release: ReleaseGraph, pull: EvidenceNode) -> tuple[list[str], list[EvidenceNode]]:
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
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        if release.target is None:
            return []
        if not release.has_changes():
            return [no_changes_finding(self.id, release, "reviews")]
        found = []
        for pull in release.pull_requests():
            approvals = release.counting_approvals(pull)
            if not approvals:
                continue
            uninvolved = without_merge_authors(pull, approvals)
            approvals = uninvolved or approvals
            on_last = on_last_commit(pull, approvals)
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
        return found or [self._without_counting_approval(release)]

    def _without_counting_approval(self, release: ReleaseGraph) -> Finding:
        gone = [r for pull in release.pull_requests() for r in release.approvals_by_deleted_accounts(pull)]
        if gone:
            return finding(
                self.id,
                Outcome.INCONCLUSIVE,
                f"{release.target.attributes['tag']}: an approval before merge is by an account that no longer "
                "exists, so this may not be a second person",
                [release.target, *gone],
            )
        detail = "no change has an approval before merge from a second person who can push"
        return nothing_there_finding(self.id, release, "reviews", detail)
