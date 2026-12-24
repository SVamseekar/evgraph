"""Plain text for a terminal: findings grouped so a person can read them at a glance.

Grouping adds no meaning (RPS §3.2.3). Findings that are met are counted; every
other finding still names its pull request or commit. Findings of rules this
module does not know are shown unchanged under "Other". A finding that repeats
another line is left out, but only when the findings that line comes from were
passed too, and never when the gate ignores a rule: then the line it repeats may
be the ignored one, and the cause of a failed gate must be shown.
"""

from __future__ import annotations

import textwrap
from typing import Iterable

from evgraph_core import EvidenceGraph, EvidenceNode, Finding, Outcome

_LABELS = {
    Outcome.EXPECTATION_MET: "Met",
    Outcome.EXPECTATION_NOT_MET: "Not met",
    Outcome.INCONCLUSIVE: "Inconclusive",
}
_ORDER = list(_LABELS)

# Each rule's section, and one line for all its met findings. Without a line, statements are shown.
_RULES = {
    "release-history-continuous": ("History", None),
    "change-has-pull-request": ("Changes", "{met} came through a pull request"),
    "change-reviewed-by-second-person": (
        "Changes",
        "{met} of {all} pull request{s}: approved before merge by a second person who can push",
    ),
    "approval-covers-merged-code": (
        "Changes",
        "{met} of {all} approved pull request{s}: the last commit was approved",
    ),
    "checks-passed-before-merge": (
        "Checks",
        "{met} of {all} pull request{s}: every check that finished before merge had passed by then",
    ),
    "release-checks-passed": ("Checks", None),
}
_RULE_ORDER = list(_RULES)
_INDENT = " " * 16
_SUBJECT_LENGTH = 60
WIDTH = 100


def one_line(text: str) -> str:
    """The text without control characters, line breaks or repeated spaces."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _subject(node: EvidenceNode) -> tuple[str, str, str] | None:
    """(statement prefix, plural-ready kind, short name) of the pull request or commit a finding is about."""
    if node.type == "PullRequest":
        number = node.attributes["number"]
        return f"Pull request #{number}: ", "pull request", f"#{number}"
    if node.type == "Commit":
        sha, title = node.attributes["sha"][:7], node.attributes["subject"]
        short = title if len(title) <= _SUBJECT_LENGTH else title[: _SUBJECT_LENGTH - 3] + "..."
        return f'Commit {sha} "{title}": ', "commit", f'{sha} "{short}"'
    return None


def _rule_lines(
    rule_id: str, findings: list[Finding], nodes: dict[str, EvidenceNode]
) -> Iterable[tuple[Outcome, str, list[str]]]:
    """(outcome, line, lines below it) for one rule."""
    _, met_line = _RULES[rule_id]
    met = [f for f in findings if f.outcome is Outcome.EXPECTATION_MET]
    if met and met_line is not None:
        pulls = sum(nodes[f.cited_node_ids[0]].type == "PullRequest" for f in findings)
        plural = "" if pulls == 1 else "s"
        yield Outcome.EXPECTATION_MET, met_line.format(met=len(met), all=pulls, s=plural), []
        findings = [f for f in findings if f.outcome is not Outcome.EXPECTATION_MET]

    groups: dict[tuple[Outcome, str, str], list[str]] = {}
    for finding in findings:
        subject = _subject(nodes[finding.cited_node_ids[0]])
        if subject is None or not finding.statement.startswith(subject[0]):
            yield finding.outcome, finding.statement, []
            continue
        prefix, kind, name = subject
        groups.setdefault((finding.outcome, kind, finding.statement[len(prefix) :]), []).append(name)
    for (outcome, kind, detail), names in groups.items():
        below = names if kind == "commit" else textwrap.wrap(", ".join(names), WIDTH - len(_INDENT))
        yield outcome, f"{len(names)} {kind}{'' if len(names) == 1 else 's'}: {detail}", below


def heading(graph: EvidenceGraph) -> list[str]:
    """What the report is about, and what the release was compared with."""
    return ["  ".join(one_line(part) for part in line.split("  ")) for line in _heading(graph, _target(graph))]


def _target(graph: EvidenceGraph) -> EvidenceNode | None:
    return next((n for n in graph.nodes if n.type == "Release" and n.attributes.get("is_target")), None)


def _heading(graph: EvidenceGraph, release: EvidenceNode | None) -> list[str]:
    if release is None:
        return [f"Evgraph report  {graph.graph_id}"]
    about = release.attributes
    lines = [f"{about['repo']}  {about['tag']}  published {about['published_at'][:10]}"]
    previous = next((n for n in graph.nodes if n.type == "Release" and not n.attributes["is_target"]), None)
    if previous is None:
        lines.append(
            "Not compared with an earlier release (choose one with --since TAG), so this covers the whole history"
        )
    else:
        lines.append(f"Compared with {previous.attributes['tag']}")
    return lines


def _count_changes(graph: EvidenceGraph) -> int:
    """Pull requests, plus included commits that came through none and are new to this release."""
    included = {e.target_id for e in graph.edges if e.type == "INCLUDES"}
    explained = {e.source_id for e in graph.edges if e.type in ("MERGED_THROUGH", "SAME_CONTENT_AS")}
    return sum(n.type == "PullRequest" for n in graph.nodes) + len(included - explained)


def _repeats_another_line(finding: Finding, about: EvidenceNode, has_changes: bool) -> bool:
    """True when the lines about pull requests and commits already say what this finding says."""
    if finding.rule_id == "change-reviewed-by-second-person":
        return about.type == "Commit"
    if finding.rule_id in ("approval-covers-merged-code", "checks-passed-before-merge"):
        return about.type == "Release" and has_changes
    return False


def to_text(graph: EvidenceGraph, findings: Iterable[Finding], *, ignored: frozenset[str] = frozenset()) -> str:
    """Renders findings as grouped plain text. `ignored` rules are marked, never left out."""
    nodes = {n.id: n for n in graph.nodes}
    release = _target(graph)
    changes = _count_changes(graph)
    findings = list(findings)
    leave_out_repeats = not ignored and any(f.rule_id == "change-has-pull-request" for f in findings)
    by_rule: dict[str, list[Finding]] = {}
    for finding in findings:
        if leave_out_repeats and _repeats_another_line(finding, nodes[finding.cited_node_ids[0]], changes > 0):
            continue
        by_rule.setdefault(finding.rule_id, []).append(finding)

    # Each section's lines, once each and in order: (outcome, line, lines below it, mark).
    sections: dict[str, dict[tuple[Outcome, str, tuple[str, ...], str], None]] = {}
    for rule_id in sorted(by_rule, key=lambda r: _RULE_ORDER.index(r) if r in _RULES else len(_RULES)):
        if rule_id in _RULES:
            section = _RULES[rule_id][0]
            lines = _rule_lines(rule_id, by_rule[rule_id], nodes)
        else:
            section = "Other"
            lines = ((f.outcome, f"{rule_id}: {f.statement}", []) for f in by_rule[rule_id])
        mark = " (ignored by the gate)" if rule_id in ignored else ""
        # The mark is part of what must be equal, so an ignored line never hides one that counts.
        entries = sections.setdefault(section, {})
        entries.update(dict.fromkeys((outcome, line, tuple(below), mark) for outcome, line, below in lines))

    out = heading(graph)
    if release is not None:
        sections.setdefault("Changes", {})
    for section in ("History", "Changes", "Checks", "Other"):
        if section not in sections:
            continue
        out += ["", f"Changes: {changes}" if section == "Changes" and release is not None else section]
        for outcome, line, below, mark in sorted(sections[section], key=lambda entry: _ORDER.index(entry[0])):
            out.append(f"  {_LABELS[outcome]:<14}{one_line(line)}{mark}")
            out += [_INDENT + one_line(text) for text in below]
    if not by_rule:
        out += ["", "No findings."]
    source = "GitHub" if release is not None else "the evidence"
    out += ["", f"This reports what {source} recorded. It is not a compliance verdict."]
    return "\n".join(out)
