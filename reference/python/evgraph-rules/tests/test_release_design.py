from dataclasses import replace

import pytest
from evgraph_core import EvidenceEdge, EvidenceLevel, EvidenceStrength, Outcome, Reason, rule_strength
from evgraph_rules import ChangeReviewedBySecondPersonRule, DesignDocumentChangeReviewedRule
from release_graphs import AFTER_MERGE, MERGED, NOW, node, pull, release_graph, review

MET, NOT_MET, UNKNOWN = Outcome.EXPECTATION_MET, Outcome.EXPECTATION_NOT_MET, Outcome.INCONCLUSIVE
NOT_THERE, DID_NOT = Reason.NOT_THERE, Reason.DID_NOT_LOOK
RULE = DesignDocumentChangeReviewedRule()
CAME_WITH = "Released text of the threat model in SECURITY.md came with "
LISTING = {"result": "looked", "has_c_files": False, "unread_documents": 0, "unread_places": []}


def only(rule, graph):
    findings = rule.evaluate(graph)
    assert len(findings) == 1
    return findings[0]


def threat_model(path="SECURITY.md", state="found", **more):
    return {"kind": "threat-model", "path": path, "state": state, "as_of": "release", **more}


def graph_of(*files, **listing):
    return release_graph([pull()], files=files, lookups={"reviews": "looked", "files": {**LISTING, **listing}})


def design_graph(reviews=(), *, link=True, **file_attributes):
    """A threat model whose text was last changed in commit d1, merged through #70, outside the release's changes."""
    graph = graph_of(threat_model(heading="Threat Model", **file_attributes))
    nodes = [node("commit_d1", "Commit", {"sha": "1234567890", "subject": "threats"})]
    edges = [("file_threat-model_1", "TEXT_LAST_CHANGED_IN", "commit_d1")]
    if link:
        attributes = {"number": 70, "author": "alice", "author_is_bot": False, "merged_at": MERGED,
                      "merged_by": "alice", "head_sha": "head", "commit_authors": ["alice"], "merge_authors": [],
                      "has_unknown_author": False}
        nodes.append(node("pull_70", "PullRequest", attributes))
        edges.append(("commit_d1", "MERGED_THROUGH", "pull_70"))
        for i, data in enumerate(reviews):
            nodes.append(node(f"review_d{i}", "Review", data))
            edges.append(("pull_70", "REVIEWED_BY", f"review_d{i}"))
    return replace(graph, nodes=graph.nodes + tuple(nodes),
                   edges=graph.edges + tuple(EvidenceEdge(s, t, kind, NOW) for s, kind, t in edges))


def test_design_change_was_approved():
    found = only(RULE, design_graph([review("bob")]))
    assert (found.outcome, found.reason) == (MET, None)
    assert found.statement == CAME_WITH + "pull request #70: approved before merge by bob"
    assert found.cited_node_ids == ("file_threat-model_1", "pull_70", "review_d0")


@pytest.mark.parametrize("reviews", [[], [review("alice")], [review("bob", at=AFTER_MERGE)],
                                     [review("bot", is_bot=True)]])
def test_design_change_without_a_counting_approval(reviews):
    found = only(RULE, design_graph(reviews))
    assert (found.outcome, found.reason) == (NOT_MET, NOT_THERE)
    assert found.statement.startswith(CAME_WITH + "pull request #70: no approval before merge")
    assert found.cited_node_ids[0] == "file_threat-model_1"
    assert found.cited_node_ids[-1] == "lookup_reviews"


def test_design_change_without_a_pull_request():
    found = only(RULE, design_graph(link=False))
    assert (found.outcome, found.reason) == (NOT_MET, NOT_THERE)
    assert found.statement == (
        "Commit 1234567 gave the threat model in SECURITY.md its released text, and GitHub shows no pull request "
        "for it merged before the release"
    )
    assert found.cited_node_ids == ("file_threat-model_1", "commit_d1", "lookup_reviews")


def test_design_change_does_not_count_as_a_change_of_the_release():
    graph = design_graph([review("bob")])
    assert not any("#70" in f.statement for f in ChangeReviewedBySecondPersonRule().evaluate(graph))


@pytest.mark.parametrize("attributes, statement", [
    ({"changes_looked_at": 30},
     "its text did not change in the last 30 changes to the file, and evgraph did not look further back"),
    ({"changes_looked_at": 29}, "evgraph could not tell which change last altered its text"),
    ({"changes_looked_at": 1}, "evgraph could not tell which change last altered its text"),
    ({}, "evgraph could not tell which change last altered its text"),
    ({"changes_looked_at": 0}, "evgraph looks for the review of three threat models only"),
])
def test_change_that_is_not_known(attributes, statement):
    found = only(RULE, graph_of(threat_model("docs/c.md", heading="Threats", **attributes)))
    assert (found.outcome, found.reason) == (UNKNOWN, DID_NOT)
    assert found.statement == f"Threat model in docs/c.md: {statement}"
    assert found.cited_node_ids == ("file_threat-model_1", "release_v1.1.0", "lookup_files")


def test_one_finding_for_each_threat_model():
    files = [threat_model(f"docs/{n}.md", changes_looked_at=0) for n in "abcde"]
    found = RULE.evaluate(graph_of(*files, threat_model("docs/x.pdf", "not-opened")))
    assert [f.cited_node_ids[0] for f in found] == [f"file_threat-model_{n}" for n in range(1, 6)]
    assert len({f.id for f in found}) == 5


COULD_NOT = "Could not tell whether there is a threat model, so no review of one was looked for"
NONE_FOUND = (
    "No threat model with content of its own was found in the places evgraph searches, "
    "so no review of one was looked for"
)


@pytest.mark.parametrize("files, listing, outcome, reason, statement", [
    ([], {}, NOT_MET, NOT_THERE, NONE_FOUND),
    ([threat_model(state="empty")], {}, NOT_MET, NOT_THERE, NONE_FOUND),
    ([threat_model("lib/threat-model.md", "elsewhere")], {}, NOT_MET, NOT_THERE, NONE_FOUND),
    ([threat_model(state="not-opened")], {}, UNKNOWN, DID_NOT, COULD_NOT),
    ([], {"result": "incomplete"}, UNKNOWN, DID_NOT, COULD_NOT),
])
def test_without_a_threat_model(files, listing, outcome, reason, statement):
    found = only(RULE, graph_of(*files, **listing))
    assert (found.outcome, found.reason, found.statement) == (outcome, reason, statement)


def test_silent_without_a_listing():
    assert RULE.evaluate(release_graph([pull()])) == []


def test_says_how_it_knows():
    assert RULE.id == "design-document-change-reviewed"
    assert RULE.reasoning_class is EvidenceLevel.HEURISTIC
    assert rule_strength(RULE) is EvidenceStrength.RECORDED_BY_PLATFORM


APPROVED = CAME_WITH + "pull request #70: approved before merge by "
EARLIER = "; that approval was given on an earlier commit of the pull request"


@pytest.mark.parametrize("reviews, statement", [
    ([review("bob", on="c1")], "bob" + EARLIER),
    ([review("bob", on="c1"), review("carol", on="c2")],
     "bob, carol; those approvals were given on earlier commits of the pull request"),
    ([review("bob", on=None)], "bob; GitHub does not show on which commit it was given"),
    ([review("bob", on=None), review("carol", on=None)],
     "bob, carol; GitHub does not show on which commits they were given"),
    # One may be on the last commit, so nothing is said to be earlier.
    ([review("bob", on="c1"), review("carol", on=None)],
     "bob, carol; GitHub does not show on which commit each of them was given"),
    ([review("bob", on="c1"), review("carol")], "bob, carol"),
    ([review("bob", on="c1"), review("alice")], "bob" + EARLIER),
])
def test_approval_that_is_not_on_the_last_commit(reviews, statement):
    found = only(RULE, design_graph(reviews))
    assert (found.outcome, found.reason, found.statement) == (MET, None, APPROVED + statement)


def test_nothing_is_added_to_an_approval_that_does_not_count():
    found = only(RULE, design_graph([review("alice", on="c1")]))
    assert "commit of the pull request" not in found.statement
