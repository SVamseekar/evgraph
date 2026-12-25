import pytest
from evgraph_core import EvidenceLevel, EvidenceStrength, Outcome, Reason, rule_strength
from evgraph_rules import SecurityPolicyFoundRule, ThreatModelFoundRule
from evgraph_rules._release_graph import listed
from evgraph_rules.release_documents import DocumentRule
from release_graphs import pull, release_graph

MET, NOT_MET, UNKNOWN = Outcome.EXPECTATION_MET, Outcome.EXPECTATION_NOT_MET, Outcome.INCONCLUSIVE
NOT_THERE, DID_NOT = Reason.NOT_THERE, Reason.DID_NOT_LOOK
LISTING = {"result": "looked", "has_c_files": False, "unread_documents": 0, "unread_places": []}
NO_THREAT_MODEL = "No threat model found under the English names evgraph knows, in the top folder, .github/ or docs/"
NO_POLICY = "No security policy found under the English names evgraph knows, in the top folder, .github/ or docs/"
NOR_OWNER = ". None found in a public .github repository of the owner either"
NOT_SHOWN = "GitHub did not show evgraph whether the owner has one for all repositories"


def only(rule, graph):
    findings = rule.evaluate(graph)
    assert len(findings) == 1
    return findings[0]


def file(kind="threat-model", path="SECURITY.md", state="found", **more):
    return {"kind": kind, "path": path, "state": state, "as_of": "release", **more}


def policy(path="SECURITY.md", state="found", **more):
    return file("security-policy", path, state, **more)


def owners_policy(state="found", **more):
    return policy(state=state, repo="o/.github", **more)


def answer(rule, *files, owner=None, **listing):
    lookups = {"files": {**LISTING, **listing}}
    if owner:
        lookups["owner-security-policy"] = {"result": owner, "as_of": "scan"}
    return only(rule, release_graph([pull()], files=files, lookups=lookups))


def test_silent_without_a_listing():
    assert ThreatModelFoundRule().evaluate(release_graph([pull()])) == []


@pytest.mark.parametrize("files, listing, outcome, reason, statement", [
    ([file(heading="Threat Model")], {}, MET, None, 'Threat model: SECURITY.md, heading "Threat Model"'),
    ([file(heading="Threat Model")], {"result": "incomplete"}, MET, None,
     'Threat model: SECURITY.md, heading "Threat Model"'),
    ([file(hosts=["a.org", "b.org", "c.org", "d.org"])], {}, MET, None,
     "Threat model: SECURITY.md. Links to a.org, b.org and 2 more were not opened"),
    ([file(hosts=["a.org", "b.org", "c.org"])], {}, MET, None,
     "Threat model: SECURITY.md. Links to a.org, b.org and 1 more were not opened"),
    ([file(hosts=["a.org", "b.org"]), file(path="docs/a.md", hosts=["b.org"])], {}, MET, None,
     "Threat model: SECURITY.md; docs/a.md. Links to a.org and b.org were not opened"),
    ([file(path=f"docs/{n}.md", hosts=[f"{n}.org"]) for n in "abcde"], {}, MET, None,
     "Threat model: docs/a.md; docs/b.md; docs/c.md and 2 more. Links to a.org, b.org and 1 more were not opened"),
    ([file(path="docs/a.pdf", state="not-opened"), file()], {}, MET, None, "Threat model: SECURITY.md"),
    ([file(path="docs/threat-model.pdf", state="not-opened")], {}, UNKNOWN, DID_NOT,
     "Threat model: docs/threat-model.pdf has a matching name, but evgraph did not open it"),
    ([file(path="docs/a.pdf", state="not-opened"), file(path="docs/b.pdf", state="not-opened")],
     {"result": "incomplete"}, UNKNOWN, DID_NOT,
     "Threat model: docs/a.pdf and docs/b.pdf have matching names, but evgraph did not open them"),
    ([], {"result": "incomplete"}, UNKNOWN, DID_NOT,
     "Threat model: could not tell, because GitHub sent only part of the list of files"),
    ([], {"unread_places": ["docs"]}, UNKNOWN, DID_NOT,
     "Threat model: could not tell, because docs is a link or submodule that evgraph did not follow"),
    ([file(state="empty")], {"unread_places": ["docs", "doc", "docs/a", "docs/b", "docs/c"]}, UNKNOWN, DID_NOT,
     "Threat model: could not tell, because docs, doc, docs/a and 2 more are links or submodules "
     "that evgraph did not follow"),
    ([], {"unread_documents": 1}, UNKNOWN, DID_NOT,
     "Threat model: could not tell, because evgraph did not read 1 document that is a link, too large or not text"),
    ([], {"unread_documents": 3}, UNKNOWN, DID_NOT,
     "Threat model: could not tell, because evgraph did not read 3 documents that are links, too large, "
     "too many or not text"),
    ([file(state="empty")], {}, NOT_MET, NOT_THERE,
     "Threat model: SECURITY.md exists, but has no content of its own"),
    ([file(state="empty"), file(path="docs/a.md", state="empty")], {}, NOT_MET, NOT_THERE,
     "Threat model: SECURITY.md and docs/a.md exist, but have no content of their own"),
    # The file may say much else, so only the section is called empty.
    ([file(state="empty", heading="Threat Model")], {}, NOT_MET, NOT_THERE,
     'Threat model: SECURITY.md, heading "Threat Model", has no content of its own'),
    ([file(state="empty", heading="Threat Model"), file(path="docs/a.md", state="empty")], {}, NOT_MET, NOT_THERE,
     'Threat model: SECURITY.md, heading "Threat Model"; docs/a.md have no content of their own'),
    ([file(path="docs/a.md", state="empty"), file(state="empty", heading="Threat Model")], {}, NOT_MET, NOT_THERE,
     'Threat model: docs/a.md; SECURITY.md, heading "Threat Model", have no content of their own'),
    # The heading is not the last thing before the verb when names are cut off.
    ([file(path=f"docs/{n}.md", state="empty", heading="Threat Model") for n in "abcd"], {}, NOT_MET, NOT_THERE,
     "Threat model: " + "; ".join(f'docs/{n}.md, heading "Threat Model"' for n in "abc")
     + " and 1 more have no content of their own"),
    ([], {}, NOT_MET, NOT_THERE, NO_THREAT_MODEL),
    ([file(path=".agents/threat-models.md", state="elsewhere")], {}, NOT_MET, NOT_THERE,
     NO_THREAT_MODEL + ". Related: .agents/threat-models.md has such a name in another place"),
    ([file(path=f"{n}/threat-model.md", state="elsewhere") for n in "abcd"], {}, NOT_MET, NOT_THERE,
     NO_THREAT_MODEL + ". Related: a/threat-model.md, b/threat-model.md, c/threat-model.md and 1 more "
     "have such names in other places"),
])
def test_answers(files, listing, outcome, reason, statement):
    found = answer(ThreatModelFoundRule(), *files, **listing)
    assert (found.outcome, found.reason, found.statement) == (outcome, reason, statement)


@pytest.mark.parametrize("files, owner, outcome, reason, statement", [
    ([], "not-allowed", UNKNOWN, Reason.NOT_ALLOWED_TO_LOOK,
     "Security policy: none found in the repository, and " + NOT_SHOWN),
    ([policy("a/SECURITY-POLICY.md", "elsewhere")], "not-allowed", UNKNOWN, Reason.NOT_ALLOWED_TO_LOOK,
     "Security policy: none found under the English names evgraph knows in the repository. "
     "Related: a/SECURITY-POLICY.md has such a name in another place. " + NOT_SHOWN),
    ([policy(state="template")], "not-allowed", UNKNOWN, Reason.NOT_ALLOWED_TO_LOOK,
     "Security policy: SECURITY.md still holds the unfilled text of GitHub's template, and " + NOT_SHOWN),
    ([policy(state="empty")], "not-allowed", UNKNOWN, Reason.NOT_ALLOWED_TO_LOOK,
     "Security policy: SECURITY.md exists, but has no content of its own, and " + NOT_SHOWN),
    ([policy(state="template")], None, NOT_MET, NOT_THERE,
     "Security policy: SECURITY.md still holds the unfilled text of GitHub's template"),
    ([policy(state="template"), policy("a/security-policy.md", "elsewhere")], "looked", NOT_MET, NOT_THERE,
     "Security policy: SECURITY.md still holds the unfilled text of GitHub's template" + NOR_OWNER),
    ([policy(state="empty")], "looked", NOT_MET, NOT_THERE,
     "Security policy: SECURITY.md exists, but has no content of its own" + NOR_OWNER),
    ([], "looked", NOT_MET, NOT_THERE, NO_POLICY + NOR_OWNER),
    ([policy("a/security-policy.md", "elsewhere")], "looked", NOT_MET, NOT_THERE,
     NO_POLICY + ". Related: a/security-policy.md has such a name in another place" + NOR_OWNER),
    ([owners_policy("template")], "looked", NOT_MET, NOT_THERE,
     "Security policy: SECURITY.md in o/.github still holds the unfilled text of GitHub's template"),
    ([owners_policy("empty")], "looked", NOT_MET, NOT_THERE,
     "Security policy: SECURITY.md in o/.github exists, but has no content of its own"),
    # The owner's repository has a file, so nothing may say that none was found there.
    ([policy(state="template"), owners_policy("empty")], "looked", NOT_MET, NOT_THERE,
     "Security policy: SECURITY.md still holds the unfilled text of GitHub's template"),
    ([policy(state="template"), owners_policy()], "looked", MET, None, "Security policy: SECURITY.md in o/.github"),
])
def test_policy_and_the_owner(files, owner, outcome, reason, statement):
    found = answer(SecurityPolicyFoundRule(), *files, owner=owner)
    assert (found.outcome, found.reason, found.statement) == (outcome, reason, statement)


MIXED = ("Security policy: SECURITY.md still holds the unfilled text of GitHub's template; "
         "docs/SECURITY.md exists, but has no content of its own")


@pytest.mark.parametrize("files, owner, reason, statement, cited", [
    # The repository's own files answer alone, whatever state the owner's file has.
    ([policy(state="empty"), owners_policy("template")], "looked", NOT_THERE,
     "Security policy: SECURITY.md exists, but has no content of its own", ("file_security-policy_1",)),
    ([owners_policy("not-opened"), policy(state="template")], "looked", NOT_THERE,
     "Security policy: SECURITY.md still holds the unfilled text of GitHub's template", ("file_security-policy_2",)),
    ([policy("docs/SECURITY.md", "empty"), policy(state="template")], None, NOT_THERE, MIXED,
     ("file_security-policy_2", "file_security-policy_1")),
    ([policy("docs/SECURITY.md", "empty"), policy(state="template")], "not-allowed", Reason.NOT_ALLOWED_TO_LOOK,
     MIXED + ", and " + NOT_SHOWN,
     ("file_security-policy_2", "file_security-policy_1", "lookup_owner-security-policy")),
])
def test_the_repository_before_the_owner(files, owner, reason, statement, cited):
    found = answer(SecurityPolicyFoundRule(), *files, owner=owner)
    assert (found.reason, found.statement, found.cited_node_ids) == (reason, statement, cited)


def test_policy_of_the_owner_cites_what_it_rests_on():
    def cited(*files, owner="looked"):
        return answer(SecurityPolicyFoundRule(), *files, owner=owner).cited_node_ids

    assert cited() == ("release_v1.1.0", "lookup_files", "lookup_owner-security-policy")
    assert cited(owner="not-allowed") == ("release_v1.1.0", "lookup_files", "lookup_owner-security-policy")
    assert cited(policy(state="template")) == ("file_security-policy_1", "lookup_owner-security-policy")
    assert cited(policy("a/security-policy.md", "elsewhere")) == (
        "file_security-policy_1", "release_v1.1.0", "lookup_files", "lookup_owner-security-policy")


@pytest.mark.parametrize("hosts, links", [(["a.org"], "a.org"), (["a.org", "b.org"], "a.org and b.org")])
def test_links_of_a_policy_of_the_owner(hosts, links):
    found = answer(SecurityPolicyFoundRule(), owners_policy(hosts=hosts), owner="looked")
    assert found.statement == f"Security policy: SECURITY.md in o/.github, whose links to {links} were not opened"


def test_every_file_that_counts_is_cited():
    files = [file(path="x/threat-model.md", state="elsewhere")] + [file(path=f"docs/{n}.md") for n in "abcd"]
    found = answer(ThreatModelFoundRule(), *files)
    assert found.cited_node_ids == tuple(f"file_threat-model_{n}" for n in range(2, 6))


def test_listed():
    assert [listed(list("abcde"[:n])) for n in range(1, 6)] == [
        "a", "a and b", "a, b and c", "a, b, c and 1 more", "a, b, c and 2 more"]
    assert listed(list("abc"), limit=2) == "a, b and 1 more"


def test_every_document_rule_says_how_it_knows():
    classes = DocumentRule.__subclasses__()
    assert len({rule_class.kind for rule_class in classes}) == len(classes) == 11
    for rule_class in classes:
        assert rule_strength(rule_class()) is EvidenceStrength.FOUND_ONLY
        assert rule_class.reasoning_class is EvidenceLevel.HEURISTIC
        assert rule_class.id == f"{rule_class.kind}-found"
        assert answer(rule_class()).level is EvidenceLevel.HEURISTIC
