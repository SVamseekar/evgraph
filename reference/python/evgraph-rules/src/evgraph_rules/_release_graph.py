"""What the release rules share: reading a release graph, and building findings.

The graph shape is the one the GitHub release adapter documents. A graph
without a target Release node gives every rule nothing to say. With one, every
rule answers, except those that rest on what is read only for some reports:
the rules about security tools, documents, files, comparisons, settings,
signatures, attestations, immutable releases, advisories, handled alerts and
updates by a bot. A finding that rests on missing evidence gives its reason.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Iterable

from evgraph_core import (
    EvidenceGraph,
    EvidenceLevel,
    EvidenceNode,
    EvidenceStrength,
    Finding,
    Outcome,
    Reason,
    compute_finding_level,
    stable_finding_id,
)

REASONING_CLASS = EvidenceLevel.CONSISTENCY
DECISIONS = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})
# How many things a statement names, so that it cannot grow without limit.
MAX_LISTED = 3
PARTIAL_LISTING = "GitHub sent only part of the list of files"

# What a rule says about one release: the outcome, the statement, and the reason if evidence is missing.
Answer = tuple[Outcome, str, "Reason | None"]


def met(statement: str) -> Answer:
    return Outcome.EXPECTATION_MET, statement, None


def not_there(statement: str) -> Answer:
    return Outcome.EXPECTATION_NOT_MET, statement, Reason.NOT_THERE


def not_shown(statement: str) -> Answer:
    return Outcome.INCONCLUSIVE, statement, Reason.NOT_ALLOWED_TO_LOOK


def did_not_look(statement: str) -> Answer:
    return Outcome.INCONCLUSIVE, statement, Reason.DID_NOT_LOOK


def left_open(statement: str) -> Answer:
    """No reason: evgraph saw the record, and it does not settle the question."""
    return Outcome.INCONCLUSIVE, statement, None


def speaks_against(statement: str) -> Answer:
    """No reason: evgraph saw the record, and it is not what the rule expects."""
    return Outcome.EXPECTATION_NOT_MET, statement, None


def parse_time(value: str | None) -> datetime | None:
    if value is None:
        return None
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def finding(
    rule_id: str,
    outcome: Outcome,
    statement: str,
    cited: list[EvidenceNode],
    reason: Reason | None = None,
    reasoning_class: EvidenceLevel = REASONING_CLASS,
) -> Finding:
    ids = [n.id for n in cited]
    return Finding(
        id=stable_finding_id(rule_id, ids),
        rule_id=rule_id,
        level=compute_finding_level(reasoning_class, cited),
        outcome=outcome,
        statement=statement,
        cited_node_ids=tuple(ids),
        reason=reason,
    )


def pull_name(pull: EvidenceNode) -> str:
    return f"Pull request #{pull.attributes['number']}"


def commit_name(commit: EvidenceNode) -> str:
    return f'Commit {commit.attributes["sha"][:7]} "{commit.attributes["subject"]}"'


def listed(names: list[str], separator: str = ", ", limit: int = MAX_LISTED) -> str:
    """The first names, and how many more there are."""
    if len(names) > limit:
        return f"{separator.join(names[:limit])} and {len(names) - limit} more"
    if separator == ", " and len(names) > 1:
        return f"{separator.join(names[:-1])} and {names[-1]}"
    return separator.join(names)


def each_file(parts: list[str]) -> str:
    """One part for each file. The word "file" keeps the rest from reading as versions or options."""
    text = "; ".join(parts[:MAX_LISTED])
    rest = len(parts) - MAX_LISTED
    if rest > 0:
        text += f"; and {rest} more file{'' if rest == 1 else 's'}"
    return text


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

    def lookup(self, place: str) -> EvidenceNode | None:
        """The record of whether the adapter looked at `place`, if the graph has one."""
        if self.target is None:
            return None
        return next((n for n in self.linked(self.target.id, "LOOKED_AT") if n.attributes["place"] == place), None)

    def with_lookup(self, cited: list[EvidenceNode], place: str) -> list[EvidenceNode]:
        """What a finding about missing evidence cites: its subject first, where it was looked for last."""
        lookup = self.lookup(place)
        return cited if lookup is None else [*cited, lookup]

    def files(self, kind: str) -> list[EvidenceNode]:
        """The documents or files of one kind, in graph order."""
        if self.target is None:
            return []
        return [n for n in self.linked(self.target.id, "HAS_FILE") if n.attributes["kind"] == kind]

    def is_held_elsewhere(self, file: EvidenceNode) -> bool:
        """Whether another repository than the release's own holds the file."""
        return file.source["repo"] != self.target.attributes["repo"]

    def file_name(self, file: EvidenceNode, *, heading: bool = True) -> str:
        """The path, with the repository if it is another one, and the heading that was found."""
        name = file.attributes["path"]
        if self.is_held_elsewhere(file):
            name += f" in {file.source['repo']}"
        if heading and "heading" in file.attributes:
            name += f', heading "{file.attributes["heading"]}"'
        return name

    def previous(self) -> EvidenceNode | None:
        return None if self.target is None else next(iter(self.linked(self.target.id, "PRECEDED_BY")), None)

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

    def has_changes(self) -> bool:
        return bool(self.pull_requests() or self.direct_commits())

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

    def approvals_by_deleted_accounts(self, pull: EvidenceNode) -> list[EvidenceNode]:
        """Approvals before the merge that GitHub no longer links to a person."""
        return [
            r
            for r in self.reviews_before_merge(pull)
            if r.attributes["reviewer"] is None and r.attributes["state"] == "APPROVED"
        ]


class LookupRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation.

    The base of the rules that read all they need from one lookup. They are silent without it.
    """

    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM
    id: str
    place: str

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        lookup = release.lookup(self.place)
        if lookup is None:
            return []
        outcome, statement, reason = self._answer(lookup.attributes, release.target.attributes["tag"])
        return [finding(self.id, outcome, statement, [release.target, lookup], reason)]

    def _answer(self, found: dict, tag: str) -> Answer:
        raise NotImplementedError


def related_sentence(release: ReleaseGraph, files: list[EvidenceNode]) -> str:
    """What to add about files that have a matching name outside the searched places."""
    if not files:
        return ""
    names = listed([release.file_name(f) for f in files])
    if len(files) == 1:
        return f". Related: {names} has such a name in another place"
    return f". Related: {names} have such names in other places"


def not_opened(names: str, count: int) -> str:
    """What to say about files that match by name only, because their content was not read."""
    if count == 1:
        return f"{names} has a matching name, but evgraph did not open it"
    return f"{names} have matching names, but evgraph did not open them"


def not_followed(places: list[str]) -> str:
    """Why nothing can be said while a link or submodule hides a searched place."""
    if len(places) == 1:
        return f"{places[0]} is a link or submodule that evgraph did not follow"
    return f"{listed(places)} are links or submodules that evgraph did not follow"


def no_changes_finding(rule_id: str, release: ReleaseGraph, place: str) -> Finding:
    """The answer of a rule about changes for a target release that has none."""
    previous = release.previous()
    if previous is None:
        detail = "no changes were found"
    elif release.target.attributes.get("compare_status") in ("ahead", "identical"):
        detail = f"no changes since {previous.attributes['tag']}"
    else:
        # The previous release is not known to be part of this one's history, so "since" would claim too much.
        detail = f"no changes that are not already in {previous.attributes['tag']}"
    return nothing_there_finding(rule_id, release, place, detail)


def nothing_there_finding(rule_id: str, release: ReleaseGraph, place: str, detail: str) -> Finding:
    """A finding about the whole target release, because it has nothing for the rule to judge."""
    return finding(
        rule_id,
        Outcome.EXPECTATION_NOT_MET,
        f"{release.target.attributes['tag']}: {detail}",
        release.with_lookup([release.target], place),
        Reason.NOT_THERE,
    )


def is_author(pull: EvidenceNode, login: str) -> bool:
    authors = [pull.attributes["author"], *pull.attributes["commit_authors"]]
    return login.lower() in {a.lower() for a in authors if a is not None}


def without_merge_authors(pull: EvidenceNode, approvals: list[EvidenceNode]) -> list[EvidenceNode]:
    """Approvals by people who made no merge commit in the pull request. A merge commit can hold hand-made changes."""
    mergers = {login.lower() for login in pull.attributes["merge_authors"]}
    return [r for r in approvals if r.attributes["reviewer"].lower() not in mergers]


def on_last_commit(pull: EvidenceNode, approvals: list[EvidenceNode]) -> list[EvidenceNode]:
    return [r for r in approvals if r.attributes["commit_sha"] == pull.attributes["head_sha"]]


def names(reviews: Iterable[EvidenceNode]) -> str:
    return ", ".join(r.attributes["reviewer"] for r in reviews)
