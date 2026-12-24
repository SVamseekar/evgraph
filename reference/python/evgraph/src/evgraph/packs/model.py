"""What a framework pack holds, whatever file format it came from."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date

from evgraph._text import one_line
from evgraph_core import EvidenceStrength


class PackError(ValueError):
    """A pack cannot be used. The message names the pack and, where there is one, the task.

    It can hold text of the pack, so it is kept on one line and without control characters.
    """

    def __init__(self, message: str) -> None:
        super().__init__(one_line(message))


@dataclass(frozen=True)
class Question:
    """A question a reader has, under which tasks are shown."""

    id: str
    text: str


@dataclass(frozen=True)
class RuleLink:
    """How one rule speaks to a task. `counts` is False for a rule that is only related."""

    rule_id: str
    counts: bool
    looks_for: str
    basis: str
    strength: EvidenceStrength | None


@dataclass(frozen=True)
class Review:
    """An expert's review of a task's mapping. `fingerprint` is the mapping that was reviewed."""

    reviewer: str
    date: date
    link: str
    fingerprint: str


@dataclass(frozen=True)
class Task:
    """One task of a framework. `strongest` is None when it cannot be seen in a repository."""

    id: str
    title: str
    statement: str
    source: str
    question_id: str | None
    position: int | None
    strongest: EvidenceStrength | None
    rules: tuple[RuleLink, ...]
    does_not_show: str | None
    review: Review | None
    changed_on: date | None

    @property
    def is_reviewed(self) -> bool:
        """Whether the mapping was reviewed as it is now. A later change to it ends the review."""
        return self.review is not None and self.review.fingerprint == task_fingerprint(self)


@dataclass(frozen=True)
class Pack:
    """One version of one framework. `origin` is "<package>/<file>"."""

    framework: str
    version: str
    name: str
    questions: tuple[Question, ...]
    tasks: tuple[Task, ...]
    origin: str


def _strength_name(strength: EvidenceStrength | None) -> str | None:
    return None if strength is None else strength.name


def task_fingerprint(task: Task) -> str:
    """A hash of what an expert reviews. The order of the rules and the `basis` texts are not part of it."""
    rules = sorted(
        ([link.rule_id, link.counts, _strength_name(link.strength)] for link in task.rules),
        key=lambda rule: (rule[0], rule[1], rule[2] or ""),
    )
    content = [task.title, task.statement, rules, _strength_name(task.strongest), task.does_not_show]
    compact = json.dumps(content, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(compact.encode("utf-8")).hexdigest()
