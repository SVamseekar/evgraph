"""Small builders for pack files, with an invented framework. Tests change the result to break it."""

from __future__ import annotations

import json
from typing import Any

from evgraph.packs.oscal import NAMESPACE

QUESTIONS = (("who", "Who looked?"), ("how", "How was it built?"))


def prop(name: str, value: str, **more: str) -> dict[str, Any]:
    return {"name": name, "ns": NAMESPACE, "value": value, **more}


def reference(text: str) -> dict[str, str]:
    return {"href": "#demo-rules", "rel": "reference", "text": text}


def catalog(
    *tasks: dict[str, Any],
    framework: str = "demo",
    version: str = "1.0",
    name: str = "Demo Rules",
    questions: tuple[tuple[str, str], ...] = QUESTIONS,
) -> dict[str, Any]:
    return {
        "catalog": {
            "uuid": "0b6f8c1e-6f0c-4c39-9a53-3f5b1c7d2e10",
            "metadata": {
                "title": f"{name}, evgraph pack",
                "last-modified": "2026-01-01T00:00:00Z",
                "version": "0.1.0",
                "oscal-version": "1.2.3",
                "props": [
                    prop("pack-format", "1"),
                    prop("framework", framework),
                    prop("framework-version", version),
                    prop("framework-name", name),
                    *(prop("question", text, **{"class": question_id}) for question_id, text in questions),
                ],
            },
            "groups": [{"id": "D", "class": "group", "title": "Demo", "controls": list(tasks)}],
        }
    }


def rule(
    rule_id: str,
    use: str = "counts",
    *,
    strength: str | None = None,
    looks_for: str = "An approval by a second person",
    basis: str | None = "Based on demo example 1",
    own_judgement: str | None = None,
) -> dict[str, Any]:
    """One rule link. `basis=None` leaves out the reference; `own_judgement` adds evgraph's own reason."""
    props = [
        {"name": "method", "ns": "http://csrc.nist.gov/ns/rmf", "value": "EXAMINE"},
        prop("rule-id", rule_id),
        prop("use", use),
    ]
    if strength is not None:
        props.append(prop("strength", strength))
    if own_judgement is not None:
        props.append(prop("own-judgement", own_judgement))
    return {
        "name": "assessment-method",
        "props": props,
        "links": [] if basis is None else [reference(basis)],
        "parts": [{"name": "assessment-objects", "prose": looks_for}],
    }


def task(
    id: str,
    *rules: dict[str, Any],
    strongest: str = "recorded-by-platform",
    question: str | None = None,
    position: int | None = None,
    title: str = "Look at the change",
    statement: str = "Have a second person look at every change.",
    source: str = "Demo Rules, table 1",
    does_not_show: str | None = "that the reviewer looked closely",
    review: tuple[str, str, str, str] | None = None,
    changed_on: str | None = None,
) -> dict[str, Any]:
    """One task. `review` is (reviewer, date, link, fingerprint).

    The question is "who" and the position 1 unless given. A "claimed-only" task has neither unless given.
    """
    if strongest != "claimed-only":
        question = "who" if question is None else question
        position = 1 if position is None else position
    props = [{"name": "label", "value": id}, prop("strongest", strongest)]
    if question is not None:
        props.append(prop("question-id", question))
    if position is not None:
        props.append(prop("position", str(position)))
    if review is None:
        props.append(prop("expert-review", "not-reviewed"))
    else:
        names = ("reviewer", "review-date", "review-link", "review-fingerprint")
        props.append(prop("expert-review", "reviewed"))
        props.extend(prop(name, value) for name, value in zip(names, review))
    if changed_on is not None:
        props.append(prop("changed-on", changed_on))
    parts = [{"id": f"{id}_smt", "name": "statement", "prose": statement}, *rules]
    if does_not_show is not None:
        parts.append({"name": "does-not-show", "ns": NAMESPACE, "prose": does_not_show})
    return {
        "id": id,
        "class": "task",
        "title": title,
        "props": props,
        "links": [reference(source)],
        "parts": parts,
    }


def raw(catalog: dict[str, Any]) -> bytes:
    return json.dumps(catalog).encode("utf-8")
