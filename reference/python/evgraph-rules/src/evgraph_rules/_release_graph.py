"""What the six release rules share: reading a release graph, and building findings.

The graph shape is the one the GitHub release adapter documents. A graph
without a target Release node gives every rule nothing to say.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Iterable

from evgraph_core import (
    EvidenceGraph,
    EvidenceLevel,
    EvidenceNode,
    Finding,
    Outcome,
    compute_finding_level,
    stable_finding_id,
)

REASONING_CLASS = EvidenceLevel.CONSISTENCY
DECISIONS = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


def parse_time(value: str | None) -> datetime | None:
    if value is None:
        return None
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def finding(rule_id: str, outcome: Outcome, statement: str, cited: list[EvidenceNode]) -> Finding:
    ids = [n.id for n in cited]
    return Finding(
        id=stable_finding_id(rule_id, ids),
        rule_id=rule_id,
        level=compute_finding_level(REASONING_CLASS, cited),
        outcome=outcome,
        statement=statement,
        cited_node_ids=tuple(ids),
    )


def pull_name(pull: EvidenceNode) -> str:
    return f"Pull request #{pull.attributes['number']}"


class ReleaseGraph:
    """Reads one graph. Edges are indexed once, because a release can hold tens of thousands."""

    def __init__(self, graph: EvidenceGraph) -> None:
        nodes = {n.id: n for n in graph.nodes}
        self._linked: dict[tuple[str, str], list[EvidenceNode]] = defaultdict(list)
        for edge in graph.edges:
            self._linked[edge.source_id, edge.type].append(nodes[edge.target_id])
        self.target = next((n for n in graph.nodes if n.type == "Release" and n.attributes.get("is_target")), None)

    def linked(self, node_id: str, edge_type: str) -> list[EvidenceNode]:
        return self._linked.get((node_id, edge_type), [])

    def commits(self) -> list[EvidenceNode]:
        return [] if self.target is None else self.linked(self.target.id, "INCLUDES")

    def pull_requests(self) -> list[EvidenceNode]:
        """Each pull request once, however many commits it brought in."""
        pulls = {p.id: p for c in self.commits() for p in self.linked(c.id, "MERGED_THROUGH")}
        return list(pulls.values())

    def rewritten_commits(self) -> list[EvidenceNode]:
        return [c for c in self.commits() if self.linked(c.id, "SAME_CONTENT_AS")]

    def direct_commits(self) -> list[EvidenceNode]:
        return [
            c
            for c in self.commits()
            if not self.linked(c.id, "MERGED_THROUGH") and not self.linked(c.id, "SAME_CONTENT_AS")
        ]

    def reviews_before_merge(self, pull: EvidenceNode) -> list[EvidenceNode]:
        merged_at = parse_time(pull.attributes["merged_at"])
        return [
            r for r in self.linked(pull.id, "REVIEWED_BY") if parse_time(r.attributes["submitted_at"]) <= merged_at
        ]

    def decisions(self, pull: EvidenceNode) -> list[EvidenceNode]:
        """Each known reviewer's latest decision before the merge. A comment is not a decision."""
        latest: dict[str, EvidenceNode] = {}
        for review in sorted(self.reviews_before_merge(pull), key=lambda r: parse_time(r.attributes["submitted_at"])):
            reviewer = review.attributes["reviewer"]
            if reviewer is not None and review.attributes["state"] in DECISIONS:
                latest[reviewer.lower()] = review
        return list(latest.values())

    def counting_approvals(self, pull: EvidenceNode) -> list[EvidenceNode]:
        """Approvals before the merge by a person who can push and is not a known author."""
        return [
            r
            for r in self.decisions(pull)
            if r.attributes["state"] == "APPROVED"
            and not r.attributes["is_bot"]
            and r.attributes["can_push"]
            and not is_author(pull, r.attributes["reviewer"])
        ]


def is_author(pull: EvidenceNode, login: str) -> bool:
    authors = [pull.attributes["author"], *pull.attributes["commit_authors"]]
    return login.lower() in {a.lower() for a in authors if a is not None}


def without_merge_authors(pull: EvidenceNode, approvals: list[EvidenceNode]) -> list[EvidenceNode]:
    """Approvals by people who made no merge commit in the pull request. A merge commit can hold hand-made changes."""
    mergers = {login.lower() for login in pull.attributes["merge_authors"]}
    return [r for r in approvals if r.attributes["reviewer"].lower() not in mergers]


def names(reviews: Iterable[EvidenceNode]) -> str:
    return ", ".join(r.attributes["reviewer"] for r in reviews)
