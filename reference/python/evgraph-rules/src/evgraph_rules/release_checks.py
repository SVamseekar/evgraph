"""The two check rules for a release.

checks-passed-before-merge: judged for each pull request at its merge time.
release-checks-passed: judged for the released commit at the publish time.

A check that finished after the cutoff never helps or hurts a result.
Skipped and neutral checks are neither passed nor failed, only counted.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime

from evgraph_core import EvidenceGraph, EvidenceNode, EvidenceStrength, Finding, Outcome, Reason

from evgraph_rules._release_graph import (
    REASONING_CLASS,
    ReleaseGraph,
    finding,
    no_changes_finding,
    nothing_there_finding,
    parse_time,
    pull_name,
)

NOT_JUDGED = ("skipped", "neutral")
MAX_NAMED = 5


def _finished_at(check: EvidenceNode) -> datetime | None:
    return parse_time(check.attributes["completed_at"])


def run_number(check: EvidenceNode) -> int:
    """GitHub's ids grow, so a newer run has the higher number."""
    number = check.id.rpartition("_")[2]
    return int(number) if number.isdigit() else 0


def _age(check: EvidenceNode) -> tuple[datetime, int]:
    """Sorts older runs first, also when two finished in the same second."""
    return _finished_at(check), run_number(check)


def _still_open(checks: list[EvidenceNode]) -> list[EvidenceNode]:
    """Runs without a result that are the newest of their group and name. An older one was replaced."""
    newest: dict[tuple[str, str], EvidenceNode] = {}
    for check in sorted(checks, key=run_number):
        newest[check.attributes["group"], check.attributes["name"]] = check
    return [c for c in newest.values() if _finished_at(c) is None and not _failed_undated(c)]


def _failed_undated(check: EvidenceNode) -> bool:
    """Failed, but GitHub gives no finish time, so it cannot be placed before or after the cutoff."""
    conclusion = check.attributes["conclusion"]
    return _finished_at(check) is None and conclusion not in (None, "success", *NOT_JUDGED)


def run_key(check: EvidenceNode) -> tuple:
    """What a finished run and its copies have in common."""
    a = check.attributes
    return a["group"], a["name"], a["conclusion"], a.get("started_at"), a["completed_at"]


def without_copies(checks: list[EvidenceNode]) -> list[EvidenceNode]:
    """Each finished run once.

    Re-running some jobs of a workflow copies its other finished jobs into the new attempt, with a new
    id and the same times.
    """
    once: dict[object, EvidenceNode] = {}
    for check in checks:
        once.setdefault(check.id if check.attributes["completed_at"] is None else run_key(check), check)
    return list(once.values())


def _latest(checks: list[EvidenceNode]) -> list[EvidenceNode]:
    """The last run of each check.

    A run replaces an earlier one of the same group and name only when it started after that one
    finished. Runs that overlap are separate jobs that share a name. A skipped or neutral run says
    nothing about a check, so it replaces neither a pass nor a failure.
    """
    latest: dict[tuple[str, str], list[EvidenceNode]] = defaultdict(list)
    for check in sorted(checks, key=_age):
        jobs = latest[check.attributes["group"], check.attributes["name"]]
        started = parse_time(check.attributes.get("started_at")) or _finished_at(check)
        silent = check.attributes["conclusion"] in NOT_JUDGED
        replaceable = [
            i
            for i, job in enumerate(jobs)
            if _finished_at(job) <= started and (not silent or job.attributes["conclusion"] in NOT_JUDGED)
        ]
        if replaceable:
            # A re-run is most often of the job that failed.
            jobs[min(replaceable, key=lambda i: jobs[i].attributes["conclusion"] == "success")] = check
        else:
            jobs.append(check)
    return [check for jobs in latest.values() for check in jobs]


def _named(checks: list[EvidenceNode]) -> str:
    named = ", ".join(f"{c.attributes['name']} ({c.attributes['conclusion']})" for c in checks[:MAX_NAMED])
    return named + (f" and {len(checks) - MAX_NAMED} more" if len(checks) > MAX_NAMED else "")


def judge_checks(checks: list[EvidenceNode], cutoff: datetime) -> tuple[Outcome, str]:
    """The outcome at the cutoff, and a summary of what was counted."""
    checks = without_copies(checks)
    timed = [c for c in checks if _finished_at(c) is not None]
    in_time = _latest([c for c in timed if _finished_at(c) <= cutoff])
    late = sum(_finished_at(c) > cutoff for c in timed)
    running = len(_still_open(checks))

    counts = Counter(c.attributes["conclusion"] for c in in_time)
    failed = [c for c in in_time if c.attributes["conclusion"] not in ("success", *NOT_JUDGED)]
    undated = [c for c in checks if _failed_undated(c)]
    if failed:
        outcome = Outcome.EXPECTATION_NOT_MET
    elif not counts["success"] or undated:
        outcome = Outcome.INCONCLUSIVE
    else:
        outcome = Outcome.EXPECTATION_MET

    parts = [f"{counts['success']} passed"] if counts["success"] else []
    parts += [f"{counts[c]} {c}" for c in NOT_JUDGED if counts[c]]
    if late:
        parts.append(f"{late} finished later and {'was' if late == 1 else 'were'} not counted")
    if running:
        parts.append(f"{running} not finished")
    if undated:
        parts.append(f"{len(undated)} without a finish time: {_named(undated)}")
    summary = ", ".join(parts)
    if failed:
        summary = "; ".join(filter(None, [f"{len(failed)} did not pass: {_named(failed)}", summary]))
    return outcome, summary


def _check_finding(
    rule_id: str, release: ReleaseGraph, subject: str, moment: str, cutoff: datetime, about: EvidenceNode
) -> Finding:
    checks = release.linked(about.id, "CHECKED_BY")
    outcome, summary = judge_checks(checks, cutoff)
    if outcome is Outcome.EXPECTATION_MET:
        text = f"every check that finished before {moment} had passed by then"
    elif outcome is Outcome.EXPECTATION_NOT_MET:
        text = f"not every check that finished before {moment} had passed by then"
    elif checks:
        text = f"GitHub shows no clear result from before {moment}"
    else:
        text = f"GitHub shows no check from before {moment}; it removes old check records after some time"
    statement = f"{subject}: {text}" + (f" ({summary})" if summary else "")
    if not checks:
        return finding(rule_id, outcome, statement, release.with_lookup([about], "checks"), Reason.MAY_BE_DELETED)
    return finding(rule_id, outcome, statement, [about, *checks])


class ChecksPassedBeforeMergeRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    id = "checks-passed-before-merge"
    name = "Checks passed before merge"
    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        if release.target is None:
            return []
        if not release.has_changes():
            return [no_changes_finding(self.id, release, "checks")]
        pulls = release.pull_requests()
        if not pulls:
            detail = "no change came through a pull request linked by GitHub and merged before the release"
            return [nothing_there_finding(self.id, release, "checks", detail)]
        return [
            _check_finding(
                self.id, release, pull_name(pull), "merge", parse_time(pull.attributes["merged_at"]), pull
            )
            for pull in pulls
        ]


class ReleaseChecksPassedRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    id = "release-checks-passed"
    name = "Release checks passed"
    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        target = release.target
        if target is None:
            return []
        return [
            _check_finding(
                self.id,
                release,
                target.attributes["tag"],
                "release",
                parse_time(target.attributes["published_at"]),
                target,
            )
        ]
