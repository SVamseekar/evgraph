"""The rules that say which documents were found.

One rule for each kind of document. A rule speaks only when the adapter recorded its listing of the
files. A document is called absent only when nothing stood in the way of seeing one.
"""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceLevel, EvidenceNode, EvidenceStrength, Finding, Outcome, Reason

from evgraph_rules._release_graph import (
    MAX_LISTED,
    PARTIAL_LISTING,
    ReleaseGraph,
    finding,
    listed,
    not_followed,
    not_opened,
    related_sentence,
)

_POLICY = "security-policy"
_TEMPLATE = "the unfilled text of GitHub's template"
_MAX_HOSTS = 2
OWNER_NOT_SHOWN = "GitHub did not show evgraph whether the owner has one for all repositories"
NONE_OF_THE_OWNER = "None found in a public .github repository of the owner either"


def _unread(count: int) -> str:
    if count == 1:
        return "evgraph did not read 1 document that is a link, too large or not text"
    return f"evgraph did not read {count} documents that are links, too large, too many or not text"


def hidden_documents(listing: EvidenceNode) -> str | None:
    """What kept evgraph from seeing a document of the repository. `listing` is the lookup "files"."""
    if listing.attributes["result"] == "incomplete":
        return PARTIAL_LISTING
    if listing.attributes["unread_places"]:
        return not_followed(listing.attributes["unread_places"])
    if listing.attributes["unread_documents"]:
        return _unread(listing.attributes["unread_documents"])
    return None


def _file_names(release: ReleaseGraph, files: list[EvidenceNode]) -> str:
    # A heading holds a comma, so files with headings are set apart by more than one.
    separator = "; " if any("heading" in f.attributes for f in files) else ", "
    return listed([release.file_name(f) for f in files], separator)


def _without_content(release: ReleaseGraph, files: list[EvidenceNode], state: str) -> str:
    """What to say about files that match but hold nothing of their own."""
    names = _file_names(release, files)
    one = len(files) == 1
    headed = any("heading" in f.attributes for f in files)
    if "heading" in files[-1].attributes and len(files) <= MAX_LISTED:
        names += ","  # ends the last heading before the verb
    if state == "template":
        return f"{names} still {'holds' if one else 'hold'} {_TEMPLATE}"
    # Under a heading only the section is empty: the file may say much else.
    exists = "" if headed else ("exists, but " if one else "exist, but ")
    return f"{names} {exists}{'has no content of its' if one else 'have no content of their'} own"


def _found(release: ReleaseGraph, files: list[EvidenceNode]) -> str:
    text = listed([release.file_name(f) for f in files], "; ")
    # Only the hosts of the files that are named.
    hosts = list(dict.fromkeys(host for f in files[:MAX_LISTED] for host in f.attributes.get("hosts", ())))
    if hosts:
        links = f"links to {listed(hosts, limit=_MAX_HOSTS)} were not opened"
        # The report says after a statement about the owner's file that it is of today: the file has to stand last.
        of_owner = len(files) == 1 and release.is_held_elsewhere(files[0])
        text += f", whose {links}" if of_owner else f". L{links[1:]}"
    return text


def bare_files(release: ReleaseGraph, files: list[EvidenceNode]) -> str:
    """What to say about templates and empty files, one part for each."""
    groups = {state: [f for f in files if f.attributes["state"] == state] for state in ("template", "empty")}
    return "; ".join(_without_content(release, group, state) for state, group in groups.items() if group)


def _by_state(release: ReleaseGraph, files: list[EvidenceNode]) -> dict[str, list[EvidenceNode]]:
    """The files of each state. Unless a file was found, the repository's own files answer before the owner's."""
    own = [f for f in files if not release.is_held_elsewhere(f)]
    if any(f.attributes["state"] in ("not-opened", "template", "empty") for f in own):
        files = own + [f for f in files if release.is_held_elsewhere(f) and f.attributes["state"] == "found"]
    return {state: [f for f in files if f.attributes["state"] == state]
            for state in ("found", "not-opened", "template", "empty", "elsewhere")}


class DocumentRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation.

    The base of the rules about one kind of document.
    """

    id: str
    name: str
    kind: str
    label: str
    reasoning_class = EvidenceLevel.HEURISTIC
    evidence_strength = EvidenceStrength.FOUND_ONLY

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        listing = release.lookup("files")
        return [] if listing is None else [self._judge(release, listing)]

    def _finding(
        self, outcome: Outcome, statement: str, cited: list[EvidenceNode], reason: Reason | None = None
    ) -> Finding:
        return finding(self.id, outcome, statement, cited, reason, self.reasoning_class)

    def _judge(self, release: ReleaseGraph, listing: EvidenceNode) -> Finding:
        files = release.files(self.kind)
        by_state = _by_state(release, files)
        if by_state["found"]:
            statement = f"{self.label}: {_found(release, by_state['found'])}"
            return self._finding(Outcome.EXPECTATION_MET, statement, by_state["found"])
        if unopened := by_state["not-opened"]:
            statement = f"{self.label}: {not_opened(_file_names(release, unopened), len(unopened))}"
            return self._finding(Outcome.INCONCLUSIVE, statement, unopened, Reason.DID_NOT_LOOK)

        looked = [release.target, listing]
        if hidden := hidden_documents(listing):
            statement = f"{self.label}: could not tell, because {hidden}"
            return self._finding(Outcome.INCONCLUSIVE, statement, looked, Reason.DID_NOT_LOOK)

        bare = [*by_state["template"], *by_state["empty"]]
        owner = release.lookup("owner-security-policy") if self.kind == _POLICY else None
        if owner is not None and owner.attributes["result"] == "not-allowed":
            if bare:
                statement = f"{self.label}: {bare_files(release, bare)}, and {OWNER_NOT_SHOWN}"
                cited = [*bare, owner]
            else:
                # What is about the owner is of today, so it stands last.
                related = by_state["elsewhere"]
                if related:
                    statement = (
                        f"{self.label}: none found under the English names evgraph knows in the repository"
                        f"{related_sentence(release, related)}. {OWNER_NOT_SHOWN}"
                    )
                else:
                    statement = f"{self.label}: none found in the repository, and {OWNER_NOT_SHOWN}"
                cited = [*related, *looked, owner]
            return self._finding(Outcome.INCONCLUSIVE, statement, cited, Reason.NOT_ALLOWED_TO_LOOK)

        if bare:
            statement, cited = f"{self.label}: {bare_files(release, bare)}", bare
        else:
            related = by_state["elsewhere"]
            statement = (
                f"No {self.label[0].lower()}{self.label[1:]} found under the English names evgraph knows, "
                f"in the top folder, .github/ or docs/{related_sentence(release, related)}"
            )
            cited = [*related, *looked]
        # A file of the owner's repository, named or not, would make this sentence false.
        if (
            owner is not None
            and owner.attributes["result"] == "looked"
            and not any(release.is_held_elsewhere(f) for f in files)
        ):
            statement += f". {NONE_OF_THE_OWNER}"
            cited.append(owner)
        return self._finding(Outcome.EXPECTATION_NOT_MET, statement, cited, Reason.NOT_THERE)


class SecurityPolicyFoundRule(DocumentRule):
    id = "security-policy-found"
    name = "Security policy found"
    kind = "security-policy"
    label = "Security policy"


class ThreatModelFoundRule(DocumentRule):
    id = "threat-model-found"
    name = "Threat model found"
    kind = "threat-model"
    label = "Threat model"


class SecurityRequirementsFoundRule(DocumentRule):
    id = "security-requirements-found"
    name = "Security requirements found"
    kind = "security-requirements"
    label = "Security requirements"


class SecurityDecisionRecordFoundRule(DocumentRule):
    id = "security-decision-record-found"
    name = "Security decision record found"
    kind = "security-decision-record"
    label = "Security decision record"


class SecureCodingStandardFoundRule(DocumentRule):
    id = "secure-coding-standard-found"
    name = "Secure coding standard found"
    kind = "secure-coding-standard"
    label = "Secure coding standard"


class CodeReviewRuleFoundRule(DocumentRule):
    id = "code-review-rule-found"
    name = "Code review rule found"
    kind = "code-review-rule"
    label = "Code review rule"


class SecurityTestPlanFoundRule(DocumentRule):
    id = "security-test-plan-found"
    name = "Security test plan found"
    kind = "security-test-plan"
    label = "Security test plan"


class SecurityToolListFoundRule(DocumentRule):
    id = "security-tool-list-found"
    name = "List of security tools found"
    kind = "security-tool-list"
    label = "List of security tools"


class SecurityCriteriaFoundRule(DocumentRule):
    id = "security-criteria-found"
    name = "Security criteria found"
    kind = "security-criteria"
    label = "Security criteria"


class SecureSettingsFoundRule(DocumentRule):
    id = "secure-settings-found"
    name = "Description of secure settings found"
    kind = "secure-settings"
    label = "Description of secure settings"


class StyleGuideFoundRule(DocumentRule):
    id = "style-guide-found"
    name = "Style guide found"
    kind = "style-guide"
    label = "Style guide"
