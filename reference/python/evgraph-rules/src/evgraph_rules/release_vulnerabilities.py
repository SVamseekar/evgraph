"""Rules about published security advisories, and about Dependabot alerts that were handled.

Each rule speaks only when the adapter recorded its lookup. All records are those of the day of the scan.
That a project has no advisory, or no handled alert, says nothing about whether it had vulnerabilities.
"""

from __future__ import annotations

from collections import defaultdict

from evgraph_core import EvidenceGraph, EvidenceNode, EvidenceStrength, Finding

from evgraph_rules._release_graph import (
    REASONING_CLASS,
    Answer,
    LookupRule,
    ReleaseGraph,
    finding,
    left_open,
    listed,
    met,
    not_shown,
    not_there,
    speaks_against,
)

_FIXED_NUMBER = "release on GitHub with the number of a fixed version"
# A fixed version "5" with the tag v5 is not recognized.
_NUMBERS_COMPARED = "Evgraph compares only numbers of two or more parts, such as 1.2"
# The same for no open alert as for many, so that it tells nobody whether there is one.
_NO_OPEN_ALERTS = "Evgraph does not show open alerts, whether or not there are any"


def _published(count: int) -> str:
    return f"{count} published advisor{'y' if count == 1 else 'ies'}"


def _any_of(count: int) -> str:
    return "the only published advisory" if count == 1 else f"any of the {_published(count)}"


def _ids(advisories: list[EvidenceNode]) -> str:
    return listed([advisory.attributes["ghsa_id"] for advisory in advisories])


class _AdvisoryRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation.

    The base of the rules about the published advisories of the repository. They are silent without that lookup.
    """

    reasoning_class = REASONING_CLASS
    id: str
    none = "No published advisory"

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        lookup = release.lookup("advisories")
        if lookup is None:
            return []
        advisories = release.linked(release.target.id, "HAS_ADVISORY")
        if lookup.attributes["result"] == "not-allowed":
            answers = [(not_shown("GitHub did not show evgraph the advisories"), [lookup])]
        elif not advisories:
            answers = [(not_there(self.none), [lookup])]
        else:
            answers = self._answers(advisories, release.target.attributes["tag"])
        return [
            finding(self.id, outcome, statement, [release.target, *cited], reason)
            for (outcome, statement, reason), cited in answers
        ]

    def _answers(self, advisories: list[EvidenceNode], tag: str) -> list[tuple[Answer, list[EvidenceNode]]]:
        """Each answer with the advisories it rests on. No two answers may rest on the same ones."""
        raise NotImplementedError


class AdvisoryPublishedRule(_AdvisoryRule):
    """The repository has a published security advisory with a severity.

    It does not show that every vulnerability got one, or that the severity is right.
    """

    id = "advisory-published"
    name = "Security advisories published"
    evidence_strength = EvidenceStrength.FOUND_ONLY
    none = "No published advisory. This does not say whether there were vulnerabilities"

    def _answers(self, advisories: list[EvidenceNode], tag: str) -> list[tuple[Answer, list[EvidenceNode]]]:
        total = len(advisories)
        rated = sum(advisory.attributes["severity"] is not None for advisory in advisories)
        if not rated:
            which = "without a severity" if total == 1 else "none with a severity"
            return [(left_open(f"{_published(total)}, {which}"), advisories)]
        if total == 1:
            which = "with a severity"
        elif rated == total:
            which = "each with a severity"
        else:
            which = f"{rated} of them with a severity"
        return [(met(f"{_published(total)}, {which}"), advisories)]


class AdvisoryAgreesWithDatabaseRule(_AdvisoryRule):
    """GitHub's reviewed database has the same severity as a published advisory, and a fixed version in common.

    It does not show that either is right. The two are not always independent: many records of the database
    were made from the advisory of the project.
    """

    id = "advisory-agrees-with-database"
    name = "Advisories agree with GitHub's reviewed database"
    evidence_strength = EvidenceStrength.CROSS_CHECKED
    none = "There is no published advisory to compare"

    def _answers(self, advisories: list[EvidenceNode], tag: str) -> list[tuple[Answer, list[EvidenceNode]]]:
        by_answer: dict[str, list[EvidenceNode]] = defaultdict(list)
        for advisory in advisories:
            by_answer[advisory.attributes["database"]].append(advisory)
        total, agree, differ = len(advisories), by_answer["agrees"], by_answer["differs"]
        rest = self._rest({says: len(found) for says, found in by_answer.items()}, total)
        answers = []
        if agree:
            agrees = (
                f"GitHub's reviewed database agrees with {len(agree)} of {_published(total)} on severity and, "
                "where one is named, on a fixed version"
            )
            others = [advisory for advisory in advisories if advisory.attributes["database"] != "differs"]
            answers.append((met(". ".join([agrees, *rest])), others))
        if differ:
            # Without an agreement, only this answer can say why the others were not compared.
            count = _published(len(differ)) if agree else f"{len(differ)} of {_published(total)}"
            differs = f"GitHub's reviewed database does not match {count} in severity or fixed version: {_ids(differ)}"
            if agree:
                answers.append((speaks_against(differs), differ))
            else:
                answers.append((speaks_against(". ".join([differs, *rest])), advisories))
        if not answers:
            answer = not_shown if by_answer["not-allowed"] else not_there
            statement = ". ".join([f"GitHub's reviewed database could not be compared with {_any_of(total)}", *rest])
            answers.append((answer(statement), advisories))
        return answers

    @staticmethod
    def _rest(counts: dict[str, int], total: int) -> list[str]:
        """Why the other advisories were not compared. Each part follows a sentence about the database."""

        def which(count: int, every: str) -> str:
            if total == 1:
                return "the advisory"
            return f"{every if count == total else count} of them"

        parts = []
        if absent := counts.get("absent"):
            # The database may hold a withdrawn record, or one under a package that the advisory does not name.
            its = "its" if absent == 1 else "their"
            parts.append(f"It lists no current record of {which(absent, 'any')} under {its} packages")
        if unclear := counts.get("nothing"):
            parts.append(
                f"For {which(unclear, 'all')}, the package, the severity or a fixed version is missing or unclear"
            )
        if hidden := counts.get("not-allowed"):
            parts.append(f"GitHub did not show evgraph its records of {which(hidden, 'any')}")
        return parts


class FixedVersionReleasedRule(_AdvisoryRule):
    """A published advisory names a fixed version, and a release on GitHub has that number.

    Only the numbers are compared, and only those of two or more parts; 1.2 is the same as 1.2.0. A number behind
    "<", "<=", "≤" or ">" is no fixed version. It does not show that the release holds the fix, and in a repository
    with several packages the release can be one of another package.
    """

    id = "fixed-version-released"
    name = "Fixed versions released"
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM

    def _answers(self, advisories: list[EvidenceNode], tag: str) -> list[tuple[Answer, list[EvidenceNode]]]:
        total = len(advisories)
        released = [advisory for advisory in advisories if advisory.attributes["released"]]
        if not released:
            # An advisory without a number that evgraph could read may name one all the same.
            all_read = all(advisory.attributes["fixed_versions"] for advisory in advisories)
            answer = not_there if all_read else left_open
            return [(answer(f"Evgraph found no {_FIXED_NUMBER} for {_any_of(total)}. {_NUMBERS_COMPARED}"), advisories)]
        statement = f"For {len(released)} of {_published(total)}, evgraph found a {_FIXED_NUMBER}"
        by_target = [advisory for advisory in released if tag in advisory.attributes["released"]]
        if by_target:
            statement += f". {tag} has that number for {_ids(by_target)}"
        if len(released) < total:
            statement += f". {_NUMBERS_COMPARED}"
        return [(met(statement), advisories)]


class _AlertRule(LookupRule):
    """The base of the rules about handled Dependabot alerts. The graph holds nothing about open ones."""

    place = "alerts"
    states: tuple[str, ...]
    last: str  # the attribute with the date of the last alert in one of these states, or null

    def _answer(self, found: dict, tag: str) -> Answer:
        if found["result"] == "not-allowed":
            permission = found.get("optional_permission")
            needs = f", for which the token needs the optional permission {permission}" if permission else ""
            return not_shown(f"GitHub did not show evgraph the Dependabot alerts{needs}")
        counts = [(found[state], state) for state in self.states if found[state]]
        if not counts:
            return not_there(f"No Dependabot alert is recorded as {' or '.join(self.states)}. {_NO_OPEN_ALERTS}")
        handled = ", ".join(f"{count} {state}" for count, state in counts)
        return met(f"Dependabot alerts: {handled}{self._when(counts, found[self.last])}. {_NO_OPEN_ALERTS}")

    @staticmethod
    def _when(counts: list[tuple[int, str]], last: str | None) -> str:
        if last is None:
            return ""
        if len(counts) > 1:  # "the last" alone would be read as the last one of the second state
            return f"; the last was handled on {last[:10]}"
        return f", on {last[:10]}" if counts[0][0] == 1 else f", the last on {last[:10]}"


class DependabotAlertsHandledRule(_AlertRule):
    """GitHub records a Dependabot alert of the repository as fixed or dismissed.

    It does not show that a dismissal was right, or that all alerts were handled.
    """

    id = "dependabot-alerts-handled"
    name = "Dependabot alerts handled"
    states = ("fixed", "dismissed")
    last = "last"


class DependabotAlertsFixedRule(_AlertRule):
    """GitHub records a Dependabot alert of the repository as fixed.

    It does not show that the fix is in this release, or that all alerts were fixed.
    """

    id = "dependabot-alerts-fixed"
    name = "Dependabot alerts fixed"
    states = ("fixed",)
    last = "last_fixed"
