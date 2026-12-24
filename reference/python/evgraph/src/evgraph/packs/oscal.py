"""Reads a framework pack from an OSCAL catalog in JSON.

Evgraph's additions are OSCAL properties in its own namespace. Properties in any other namespace belong to
somebody else and are ignored. Everything evgraph needs is checked, so a mistake in a pack gives a
PackError that names the pack, the task and the problem. An evgraph property that is misspelled or has no
namespace is a mistake too: ignoring it could make a pack claim more than its author wrote.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import date
from typing import Any

from evgraph.packs.model import Pack, PackError, Question, Review, RuleLink, Task
from evgraph.reporters.oscal_reporter import NAMESPACE
from evgraph_core import EvidenceStrength

PACK_FORMAT = "1"

_STRENGTHS = {
    "recorded-by-platform": EvidenceStrength.RECORDED_BY_PLATFORM,
    "found-and-cross-checked": EvidenceStrength.CROSS_CHECKED,
    "found-only": EvidenceStrength.FOUND_ONLY,
}
_STRONGEST = {**_STRENGTHS, "claimed-only": None}
_USES = {"counts": True, "related": False}
_REVIEWED = {"not-reviewed": False, "reviewed": True}

# Evgraph's property names, by the place they belong to.
_METADATA_PROPS = {"pack-format", "framework", "framework-version", "framework-name", "question"}
_TASK_PROPS = {
    "question-id",
    "position",
    "strongest",
    "expert-review",
    "reviewer",
    "review-date",
    "review-link",
    "review-fingerprint",
    "changed-on",
}
_RULE_PROPS = {"rule-id", "use", "strength", "own-judgement"}

_FORMAT = re.compile(r"[1-9][0-9]{0,8}")
_FRAMEWORK = re.compile(r"[a-z0-9-]+")
_POSITION = re.compile(r"[0-9]{1,9}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class _Problem(Exception):
    """Something wrong in a pack. The caller adds the origin."""


def read_header(raw: bytes, origin: str) -> tuple[str, str, str]:
    """The framework, its version and the format number, without reading the tasks.

    A newer format is not an error here, so that a pack can be named before it is refused.
    """
    try:
        metadata = _metadata(_catalog(raw))
        number = _format(metadata)
        if number == PACK_FORMAT:
            _check_props(metadata, _METADATA_PROPS)
        return _framework(metadata), _required(metadata, "framework-version"), number
    except _UNREADABLE as error:
        raise _broken(origin, error) from error


def read_framework(raw: bytes) -> str | None:
    """The framework a file says it is for, however broken the rest of it is; None if it says none.

    Only for telling whose a broken file is, so it reads leniently and never raises: a repeated key, other
    entries that are no objects and spaces around the name do not matter, nor does a missing namespace.
    """
    try:
        props = json.loads(raw)["catalog"]["metadata"]["props"]
    except (ValueError, RecursionError, KeyError, TypeError):
        return None
    for prop in props if isinstance(props, list) else []:
        if isinstance(prop, dict) and prop.get("name") == "framework":
            value = prop.get("value")
            if prop.get("ns", NAMESPACE) == NAMESPACE and isinstance(value, str) and value.strip():
                return value.strip()
    return None


def read_pack(raw: bytes, origin: str) -> Pack:
    try:
        catalog = _catalog(raw)
        metadata = _metadata(catalog)
        number = _format(metadata)
        if number != PACK_FORMAT:
            raise PackError(
                f"the pack {origin} needs a newer evgraph "
                f"(pack format {number}, this evgraph reads {PACK_FORMAT})"
            )
        _check_props(metadata, _METADATA_PROPS)
        questions = _questions(metadata)
        return Pack(
            framework=_framework(metadata),
            version=_required(metadata, "framework-version"),
            name=_required(metadata, "framework-name"),
            questions=questions,
            tasks=_tasks(catalog, {question.id for question in questions}),
            origin=origin,
        )
    except _UNREADABLE as error:
        raise _broken(origin, error) from error


# The last three cannot happen while every value is checked below. They are here so that a check that was
# forgotten still gives a PackError.
_UNREADABLE = (_Problem, RecursionError, KeyError, TypeError, AttributeError)


def _broken(origin: str, error: Exception) -> PackError:
    if isinstance(error, _Problem):
        problem = str(error)
    elif isinstance(error, RecursionError):
        problem = "it is nested too deeply"
    else:
        problem = f"it has an unexpected shape ({type(error).__name__}: {error})"
    return PackError(f"the pack {origin} is broken: {problem}")


# Reading JSON values of a known type


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object. Python would keep the last of two equal keys and say nothing."""
    found: dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise _Problem(f"the key {_quoted(key)} is given more than once in one object")
        found[key] = value
    return found


def _quoted(text: str) -> str:
    """Text from the pack for use in a message: short, and safe to write whatever it holds."""
    return repr(text if len(text) <= 60 else text[:57] + "...")


def _text(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _Problem(f"{what} must be text and not empty")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        # JSON can name half of a surrogate pair, which no output could show.
        raise _Problem(f"{what} has a character that cannot be written") from None
    return value


def _entries(holder: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """The list of objects under `key`; a missing one is empty."""
    entries = holder.get(key, [])
    if not isinstance(entries, list):
        raise _Problem(f"{key} must be a list")
    if not all(isinstance(entry, dict) for entry in entries):
        raise _Problem(f"every entry of {key} must be an object")
    return entries


def _only(found: list[dict[str, Any]], what: str) -> dict[str, Any] | None:
    if len(found) > 1:
        raise _Problem(f"{what} is given more than once")
    return found[0] if found else None


def _known(words: dict[str, Any], word: str, what: str) -> Any:
    if word not in words:
        raise _Problem(f"the {what} {_quoted(word)} is unknown")
    return words[word]


def _date(value: str, what: str) -> date:
    try:
        # Newer Pythons also read other ways to write a date, so the form is checked first.
        if _DATE.fullmatch(value):
            return date.fromisoformat(value)
    except ValueError:
        pass
    raise _Problem(f"the {what} {_quoted(value)} is not a date like 2026-01-31")


# Reading OSCAL properties, links and parts


def _refuse_unmarked(holder: dict[str, Any], names: set[str]) -> None:
    """A property with one of evgraph's names and no namespace is a mistake, not somebody else's."""
    for prop in _entries(holder, "props"):
        if "ns" in prop:
            _text(prop["ns"], "the namespace of a property")
        elif (name := _text(prop.get("name"), "the name of a property")) in names:
            raise _Problem(f"the property {name} needs evgraph's namespace, {NAMESPACE}")


def _check_props(holder: dict[str, Any], names: set[str]) -> None:
    _refuse_unmarked(holder, names)
    for prop in _entries(holder, "props"):
        if prop.get("ns") == NAMESPACE:
            name = _text(prop.get("name"), "the name of a property")
            if name not in names:
                raise _Problem(f"the property {_quoted(name)} is unknown")


def _props(holder: dict[str, Any], name: str) -> list[dict[str, Any]]:
    own = [prop for prop in _entries(holder, "props") if prop.get("ns") == NAMESPACE]
    return [prop for prop in own if _text(prop.get("name"), "the name of a property") == name]


def _optional(holder: dict[str, Any], name: str) -> str | None:
    prop = _only(_props(holder, name), f"the property {name}")
    return None if prop is None else _text(prop.get("value"), f"the value of {name}")


def _required(holder: dict[str, Any], name: str) -> str:
    value = _optional(holder, name)
    if value is None:
        raise _Problem(f"the property {name} is missing")
    return value


def _reference(holder: dict[str, Any]) -> str | None:
    link = _only(
        [link for link in _entries(holder, "links") if link.get("rel") == "reference"], "the reference link"
    )
    return None if link is None else _text(link.get("text"), "the text of the reference link")


def _optional_prose(holder: dict[str, Any], name: str) -> str | None:
    part = _only([part for part in _entries(holder, "parts") if part.get("name") == name], f"the part {name}")
    return None if part is None else _text(part.get("prose"), f"the prose of {name}")


def _required_prose(holder: dict[str, Any], name: str) -> str:
    prose = _optional_prose(holder, name)
    if prose is None:
        raise _Problem(f"the part {name} is missing")
    return prose


# Reading a pack


def _catalog(raw: bytes) -> dict[str, Any]:
    try:
        document = json.loads(raw, object_pairs_hook=_object)
    except ValueError as error:
        raise _Problem(f"it is not JSON ({error})") from error
    catalog = document.get("catalog") if isinstance(document, dict) else None
    if not isinstance(catalog, dict):
        raise _Problem("it is not an OSCAL catalog")
    return catalog


def _metadata(catalog: dict[str, Any]) -> dict[str, Any]:
    metadata = catalog.get("metadata")
    if not isinstance(metadata, dict):
        raise _Problem("the catalog has no metadata")
    return metadata


def _format(metadata: dict[str, Any]) -> str:
    _refuse_unmarked(metadata, {"pack-format"})
    number = _required(metadata, "pack-format")
    if not _FORMAT.fullmatch(number):
        raise _Problem(f"the pack-format {_quoted(number)} is unknown")
    return number


def _framework(metadata: dict[str, Any]) -> str:
    framework = _required(metadata, "framework")
    if not _FRAMEWORK.fullmatch(framework):
        raise _Problem(f"the framework {_quoted(framework)} may only have lower-case letters, digits and '-'")
    if framework == "none":
        raise _Problem("the framework may not be named 'none'")
    return framework


def _questions(metadata: dict[str, Any]) -> tuple[Question, ...]:
    questions: dict[str, Question] = {}
    for prop in _props(metadata, "question"):
        question_id = _text(prop.get("class"), "the class of a question")
        if question_id in questions:
            raise _Problem(f"the question {_quoted(question_id)} is given more than once")
        questions[question_id] = Question(question_id, _text(prop.get("value"), "the value of question"))
    return tuple(questions.values())


def _controls(holder: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every control at any depth. OSCAL allows controls inside groups and inside controls."""
    for control in _entries(holder, "controls"):
        yield control
        yield from _controls(control)
    for group in _entries(holder, "groups"):
        yield from _controls(group)


def _tasks(catalog: dict[str, Any], question_ids: set[str]) -> tuple[Task, ...]:
    tasks: dict[str, Task] = {}
    places: dict[tuple[str, int], str] = {}
    for control in _controls(catalog):
        task_id = _text(control.get("id"), "the id of a control")
        try:
            kind = _text(control.get("class"), "the class of a control")
            if kind == "retired":
                continue
            if kind != "task":
                raise _Problem(f"the class {_quoted(kind)} is unknown")
            if task_id in tasks:
                raise _Problem("the task is given more than once")
            task = _task(control, task_id, question_ids)
            if task.question_id is not None and task.position is not None:
                taken_by = places.setdefault((task.question_id, task.position), task_id)
                if taken_by != task_id:
                    raise _Problem(
                        f"the position {task.position} in the question {_quoted(task.question_id)} "
                        f"is already taken by {taken_by}"
                    )
            tasks[task_id] = task
        except _Problem as problem:
            raise _Problem(f"{task_id}: {problem}") from problem
    if not tasks:
        raise _Problem("it has no task")
    return tuple(tasks.values())


def _task(control: dict[str, Any], task_id: str, question_ids: set[str]) -> Task:
    _check_props(control, _TASK_PROPS)
    strongest = _known(_STRONGEST, _required(control, "strongest"), "strongest")
    claimed_only = strongest is None
    prop = _optional if claimed_only else _required
    prose = _optional_prose if claimed_only else _required_prose

    question_id = prop(control, "question-id")
    if question_id is not None and question_id not in question_ids:
        raise _Problem(f"the question {_quoted(question_id)} is unknown")
    position = prop(control, "position")
    if position is not None and not _POSITION.fullmatch(position):
        raise _Problem(f"the position {_quoted(position)} is not a whole number")
    rules = _rules(control)
    if claimed_only and rules:
        raise _Problem("a claimed-only task cannot have linked rules")
    source = _reference(control)
    if source is None:
        raise _Problem("the reference link is missing")
    changed_on = _optional(control, "changed-on")

    return Task(
        id=task_id,
        title=_text(control.get("title"), "title"),
        statement=_required_prose(control, "statement"),
        source=source,
        question_id=question_id,
        position=None if position is None else int(position),
        strongest=strongest,
        rules=rules,
        does_not_show=prose(control, "does-not-show"),
        review=_review(control),
        changed_on=None if changed_on is None else _date(changed_on, "changed-on"),
    )


def _review(control: dict[str, Any]) -> Review | None:
    if not _known(_REVIEWED, _optional(control, "expert-review") or "not-reviewed", "expert-review"):
        return None
    return Review(
        reviewer=_required(control, "reviewer"),
        date=_date(_required(control, "review-date"), "review-date"),
        link=_required(control, "review-link"),
        fingerprint=_required(control, "review-fingerprint"),
    )


def _rules(control: dict[str, Any]) -> tuple[RuleLink, ...]:
    links: dict[str, RuleLink] = {}
    for part in _entries(control, "parts"):
        if part.get("name") != "assessment-method":
            continue
        link = _rule_link(part)
        if link.rule_id in links:
            raise _Problem(f"the rule {_quoted(link.rule_id)} is linked twice")
        links[link.rule_id] = link
    return tuple(links.values())


def _rule_link(part: dict[str, Any]) -> RuleLink:
    _check_props(part, _RULE_PROPS)
    strength = _optional(part, "strength")
    return RuleLink(
        rule_id=_required(part, "rule-id"),
        counts=_known(_USES, _required(part, "use"), "use"),
        looks_for=_required_prose(part, "assessment-objects"),
        basis=_basis(part),
        strength=None if strength is None else _known(_STRENGTHS, strength, "strength"),
    )


def _basis(part: dict[str, Any]) -> str:
    reference = _reference(part)
    judgement = _optional(part, "own-judgement")
    if reference is not None and judgement is not None:
        raise _Problem("a linked rule has both a reference link and the property own-judgement")
    if reference is not None:
        return reference
    if judgement is not None:
        return f"Evgraph's own judgement: {judgement}"
    raise _Problem("a linked rule needs a reference link or the property own-judgement")
