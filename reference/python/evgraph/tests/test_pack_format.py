from __future__ import annotations

import dataclasses
import hashlib
import json
from datetime import date

import pytest

from evgraph.packs import PackError, Question, Review, RuleLink, Task, task_fingerprint
from evgraph.packs.oscal import NAMESPACE, read_header, read_pack
from evgraph.reporters import oscal_reporter
from evgraph_core import EvidenceStrength
from pack_files import catalog, prop, raw, reference, rule, task

ORIGIN = "demo_pack/demo.json"

TASK = Task(
    id="D.1",
    title="Look at the change",
    statement="Have a second person look at every change.",
    source="Demo Rules, table 1",
    question_id="who",
    position=1,
    strongest=EvidenceStrength.RECORDED_BY_PLATFORM,
    rules=(
        RuleLink("a", True, "An approval", "Based on demo example 1", None),
        RuleLink("b", False, "A check", "Based on demo example 2", EvidenceStrength.FOUND_ONLY),
    ),
    does_not_show="that the reviewer looked closely",
    review=None,
    changed_on=None,
)


def with_review(unreviewed: Task) -> Task:
    review = Review("Ada", date(2026, 1, 2), "https://example.org/review", task_fingerprint(unreviewed))
    return dataclasses.replace(unreviewed, review=review)


def read(*tasks, **changes):
    return read_pack(raw(catalog(*tasks, **changes)), ORIGIN)


# Changes to the catalog, the metadata, the first task and its first rule link. Each returns a function
# that takes a catalog and gives the broken one back.


def _metadata(pack):
    return pack["catalog"]["metadata"]


def _task(pack):
    return pack["catalog"]["groups"][0]["controls"][0]


def _rule(pack):
    return next(part for part in _task(pack)["parts"] if part["name"] == "assessment-method")


def _objects(pack):
    return _rule(pack)["parts"][0]


def _named(items, name):
    return next(item for item in items if item["name"] == name)


def set_prop(where, name, value):
    def change(pack):
        props = [p for p in where(pack)["props"] if p["name"] != name]
        where(pack)["props"] = [*props, prop(name, value)]
        return pack

    return change


def drop_prop(where, name):
    def change(pack):
        where(pack)["props"].remove(_named(where(pack)["props"], name))
        return pack

    return change


def add_prop(where, name, value, **more):
    def change(pack):
        where(pack)["props"].append(prop(name, value, **more))
        return pack

    return change


def foreign_prop(where, name):
    """The property is there, but in somebody else's namespace."""

    def change(pack):
        _named(where(pack)["props"], name)["ns"] = "https://example.org/ns"
        return pack

    return change


def set_key(where, key, value):
    def change(pack):
        where(pack)[key] = value
        return pack

    return change


def drop_key(where, key):
    def change(pack):
        del where(pack)[key]
        return pack

    return change


def drop_part(where, name):
    def change(pack):
        where(pack)["parts"].remove(_named(where(pack)["parts"], name))
        return pack

    return change


def add_part(where, part):
    def change(pack):
        where(pack)["parts"].append(part)
        return pack

    return change


def add_task(*args, **changes):
    def change(pack):
        pack["catalog"]["groups"][0]["controls"].append(task(*args, **changes))
        return pack

    return change


def reviewed_without(name):
    def change(pack):
        values = {
            "expert-review": "reviewed",
            "reviewer": "Ada",
            "review-date": "2026-01-02",
            "review-link": "https://example.org/review",
            "review-fingerprint": "sha256:0",
        }
        for key, value in values.items():
            if key != name:
                set_prop(_task, key, value)(pack)
        return pack

    return change


def reviewed_on(day):
    def change(pack):
        return set_prop(_task, "review-date", day)(reviewed_without("review-date")(pack))

    return change


def unmarked_prop(where, name, value="x"):
    """The property has no namespace at all."""

    def change(pack):
        props = [p for p in where(pack)["props"] if p["name"] != name]
        where(pack)["props"] = [*props, {"name": name, "value": value}]
        return pack

    return change


def _use(pack):
    return _named(_rule(pack)["props"], "use")


BROKEN_PACK = [
    (drop_prop(_metadata, "pack-format"), "the property pack-format is missing"),
    (foreign_prop(_metadata, "pack-format"), "the property pack-format is missing"),
    (set_prop(_metadata, "pack-format", "one"), "the pack-format 'one' is unknown"),
    (set_prop(_metadata, "pack-format", "0"), "the pack-format '0' is unknown"),
    (add_prop(_metadata, "pack-format", "1"), "the property pack-format is given more than once"),
    (drop_prop(_metadata, "framework"), "the property framework is missing"),
    (set_prop(_metadata, "framework", "Demo"), "the framework 'Demo' may only have"),
    (set_prop(_metadata, "framework", "demo\n"), "may only have lower-case letters, digits and '-'"),
    (set_prop(_metadata, "framework", "none"), "the framework may not be named 'none'"),
    (drop_prop(_metadata, "framework-version"), "the property framework-version is missing"),
    (drop_prop(_metadata, "framework-name"), "the property framework-name is missing"),
    (set_prop(_metadata, "framework-name", " "), "the value of framework-name must be text"),
    (add_prop(_metadata, "question", "Who?", **{"class": "who"}), "the question 'who' is given more than once"),
    (add_prop(_metadata, "question", "Who?"), "the class of a question must be text"),
    (add_prop(_metadata, "question", 3, **{"class": "x"}), "the value of question must be text"),
    (set_key(_metadata, "props", {}), "props must be a list"),
    (set_key(_metadata, "props", ["x"]), "every entry of props must be an object"),
    (set_key(lambda pack: pack["catalog"], "groups", None), "groups must be a list"),
    (set_key(_task, "id", 3), "the id of a control must be text"),
    (drop_key(_task, "id"), "the id of a control must be text"),
    (set_key(_task, "id", "D\ud800"), "the id of a control has a character that cannot be written"),
    (add_prop(_metadata, "framwork", "x"), "the property 'framwork' is unknown"),
    (add_prop(_metadata, "strength", "found-only"), "the property 'strength' is unknown"),
    *(
        (unmarked_prop(_metadata, name), f"the property {name} needs evgraph's namespace")
        for name in ("pack-format", "framework", "framework-version", "framework-name", "question")
    ),
    (set_key(lambda pack: pack["catalog"], "groups", []), "it has no task"),
    (set_key(_task, "class", "retired"), "it has no task"),
]

BROKEN_TASK = [
    (set_key(_task, "class", "practice"), "the class 'practice' is unknown"),
    (set_key(_task, "class", "x" * 5000), "the class 'xxx"),
    (set_key(_task, "class", ["task"]), "the class of a control must be text"),
    (drop_key(_task, "class"), "the class of a control must be text"),
    (add_task("D.1", position=2), "the task is given more than once"),
    (drop_key(_task, "title"), "title must be text"),
    (set_key(_task, "title", 3), "title must be text"),
    (drop_key(_task, "props"), "the property strongest is missing"),
    (drop_prop(_task, "question-id"), "the property question-id is missing"),
    (foreign_prop(_task, "question-id"), "the property question-id is missing"),
    (set_prop(_task, "question-id", "why"), "the question 'why' is unknown"),
    (drop_prop(_task, "position"), "the property position is missing"),
    (set_prop(_task, "position", "first"), "the position 'first' is not a whole number"),
    (set_prop(_task, "position", "-1"), "the position '-1' is not a whole number"),
    (set_prop(_task, "position", "1.5"), "the position '1.5' is not a whole number"),
    (set_prop(_task, "position", "²"), "is not a whole number"),
    (set_prop(_task, "position", "9" * 5000), "is not a whole number"),
    (set_prop(_task, "position", 1), "the value of position must be text"),
    (drop_prop(_task, "strongest"), "the property strongest is missing"),
    (foreign_prop(_task, "strongest"), "the property strongest is missing"),
    (add_prop(_task, "strongest", "found-only"), "the property strongest is given more than once"),
    (set_prop(_task, "strongest", "strong"), "the strongest 'strong' is unknown"),
    (set_prop(_task, "strongest", ["found-only"]), "the value of strongest must be text"),
    (set_prop(_task, "strongest", "claimed-only"), "a claimed-only task cannot have linked rules"),
    (set_prop(_task, "expert-review", "yes"), "the expert-review 'yes' is unknown"),
    (reviewed_without("reviewer"), "the property reviewer is missing"),
    (reviewed_without("review-date"), "the property review-date is missing"),
    (reviewed_without("review-link"), "the property review-link is missing"),
    (reviewed_without("review-fingerprint"), "the property review-fingerprint is missing"),
    (reviewed_on("20260102"), "the review-date '20260102' is not a date like 2026-01-31"),
    (reviewed_on("2026-02-30"), "the review-date '2026-02-30' is not a date like 2026-01-31"),
    (set_prop(_task, "changed-on", "soon"), "the changed-on 'soon' is not a date like 2026-01-31"),
    (drop_key(_task, "links"), "the reference link is missing"),
    (set_key(_task, "links", [{"rel": "related", "text": "x"}]), "the reference link is missing"),
    (set_key(_task, "links", [reference("x"), reference("y")]), "the reference link is given more than once"),
    (set_key(_task, "links", [{"rel": "reference"}]), "the text of the reference link must be text"),
    (set_key(_task, "links", 3), "links must be a list"),
    (set_key(_task, "parts", None), "parts must be a list"),
    (drop_part(_task, "statement"), "the part statement is missing"),
    (add_part(_task, {"name": "statement", "prose": "x"}), "the part statement is given more than once"),
    (add_part(_task, {"name": "does-not-show", "prose": "x"}), "the part does-not-show is given more than once"),
    (drop_part(_task, "does-not-show"), "the part does-not-show is missing"),
    (set_key(lambda pack: _task(pack)["parts"][0], "prose", 3), "the prose of statement must be text"),
    (add_part(_task, rule("r", "related")), "the rule 'r' is linked twice"),
    (drop_prop(_rule, "rule-id"), "the property rule-id is missing"),
    (foreign_prop(_rule, "rule-id"), "the property rule-id is missing"),
    (drop_prop(_rule, "use"), "the property use is missing"),
    (set_prop(_rule, "use", "maybe"), "the use 'maybe' is unknown"),
    (set_prop(_rule, "strength", "claimed-only"), "the strength 'claimed-only' is unknown"),
    (drop_part(_rule, "assessment-objects"), "the part assessment-objects is missing"),
    (drop_key(_objects, "prose"), "the prose of assessment-objects must be text"),
    (set_key(_rule, "links", []), "a linked rule needs a reference link or the property own-judgement"),
    (add_prop(_rule, "own-judgement", "x"), "has both a reference link and the property own-judgement"),
    (set_key(_use, "name", ["use"]), "the name of a property must be text"),
    (set_key(_use, "ns", None), "the namespace of a property must be text"),
    (add_prop(_task, "changedon", "2026-01-02"), "the property 'changedon' is unknown"),
    (add_prop(_task, "y" * 5000, "x"), "the property 'yyy"),
    (add_prop(_rule, "strenght", "found-only"), "the property 'strenght' is unknown"),
    *(
        (unmarked_prop(_task, name), f"the property {name} needs evgraph's namespace")
        for name in (
            "question-id",
            "position",
            "strongest",
            "expert-review",
            "reviewer",
            "review-date",
            "review-link",
            "review-fingerprint",
            "changed-on",
        )
    ),
    *(
        (unmarked_prop(_rule, name), f"the property {name} needs evgraph's namespace")
        for name in ("rule-id", "use", "strength", "own-judgement")
    ),
    (set_key(_task, "title", "Look \ud800"), "title has a character that cannot be written"),
    (set_key(_objects, "prose", "\udfff"), "the prose of assessment-objects has a character that cannot"),
]


@pytest.mark.parametrize("change, problem", BROKEN_PACK + BROKEN_TASK)
def test_broken_pack_names_pack_and_problem(change, problem):
    with pytest.raises(PackError) as error:
        read_pack(raw(change(catalog(task("D.1", rule("r"))))), ORIGIN)
    assert str(error.value).startswith(f"the pack {ORIGIN} is broken: ")
    assert problem in str(error.value)
    str(error.value).encode("utf-8")
    assert len(str(error.value)) < 250


@pytest.mark.parametrize("change, problem", BROKEN_TASK)
def test_a_problem_in_a_task_names_the_task(change, problem):
    with pytest.raises(PackError) as error:
        read_pack(raw(change(catalog(task("D.1", rule("r"))))), ORIGIN)
    assert str(error.value).startswith(f"the pack {ORIGIN} is broken: D.1: ")


def test_a_repeated_position_names_the_second_task():
    with pytest.raises(PackError) as error:
        read(task("D.1"), task("D.2"))
    assert str(error.value) == (
        f"the pack {ORIGIN} is broken: D.2: the position 1 in the question 'who' is already taken by D.1"
    )


@pytest.mark.parametrize(
    "content",
    [
        b"\xff\xfe",
        b"\xff\xff\xff",
        b"",
        b"[]",
        b"3",
        b"{}",
        b'{"catalog": []}',
        b'{"catalog": {}}',
        b'{"catalog": {"metadata": null}}',
        b"[" * 200_000,
        b'{"catalog": ' * 200_000,
    ],
    ids=lambda content: repr(content[:40]),
)
@pytest.mark.parametrize("reader", [read_header, read_pack])
def test_a_file_that_is_no_pack_gives_a_pack_error(reader, content):
    with pytest.raises(PackError, match="demo_pack/demo.json"):
        reader(content, ORIGIN)


@pytest.mark.parametrize("depth", [500, 5_000])
def test_deeply_nested_groups_never_leak_a_traceback(depth):
    pack = raw(catalog(task("D.1"))).decode()
    marker = '"controls": ['
    before, after = pack.split(marker)
    nested = before + '"groups": [{' * depth + marker + after.replace("}]}}", "}]" + "}]" * depth + "}}")
    try:
        assert [t.id for t in read_pack(nested.encode(), ORIGIN).tasks] == ["D.1"]
    except PackError as error:
        assert "nested too deeply" in str(error)


def test_reads_a_task():
    pack = read(task("D.1", rule("change-reviewed-by-second-person")))
    assert (pack.framework, pack.version, pack.name, pack.origin) == ("demo", "1.0", "Demo Rules", ORIGIN)
    assert pack.questions == (Question("who", "Who looked?"), Question("how", "How was it built?"))
    assert pack.tasks == (
        Task(
            id="D.1",
            title="Look at the change",
            statement="Have a second person look at every change.",
            source="Demo Rules, table 1",
            question_id="who",
            position=1,
            strongest=EvidenceStrength.RECORDED_BY_PLATFORM,
            rules=(
                RuleLink(
                    rule_id="change-reviewed-by-second-person",
                    counts=True,
                    looks_for="An approval by a second person",
                    basis="Based on demo example 1",
                    strength=None,
                ),
            ),
            does_not_show="that the reviewer looked closely",
            review=None,
            changed_on=None,
        ),
    )


def test_reads_the_optional_parts_of_a_task():
    review = ("Ada", "2026-01-02", "https://example.org/review", "sha256:0")
    linked = rule("r", "related", strength="found-only", basis=None, own_judgement="it is close")
    found = read(task("D.1", linked, review=review, changed_on="2026-01-03")).tasks[0]
    assert found.rules[0].counts is False
    assert found.rules[0].strength is EvidenceStrength.FOUND_ONLY
    assert found.rules[0].basis == "Evgraph's own judgement: it is close"
    assert found.review == Review("Ada", date(2026, 1, 2), "https://example.org/review", "sha256:0")
    assert found.changed_on == date(2026, 1, 3)
    assert not found.is_reviewed


@pytest.mark.parametrize(
    "word, strength",
    [
        ("recorded-by-platform", EvidenceStrength.RECORDED_BY_PLATFORM),
        ("found-and-cross-checked", EvidenceStrength.CROSS_CHECKED),
        ("found-only", EvidenceStrength.FOUND_ONLY),
    ],
)
def test_reads_every_strength(word, strength):
    found = read(task("D.1", rule("r", strength=word), strongest=word)).tasks[0]
    assert (found.strongest, found.rules[0].strength) == (strength, strength)


def test_claimed_only_tasks_need_no_question_position_or_limit():
    pack = read(*(task(id, strongest="claimed-only", does_not_show=None) for id in ("D.1", "D.2")))
    for found in pack.tasks:
        assert (found.strongest, found.question_id, found.position, found.does_not_show) == (None,) * 4


def test_the_same_position_in_two_questions_is_fine():
    assert len(read(task("D.1"), task("D.2", question="how")).tasks) == 2


def test_a_missing_expert_review_means_not_reviewed():
    pack = drop_prop(_task, "expert-review")(catalog(task("D.1")))
    assert read_pack(raw(pack), ORIGIN).tasks[0].review is None


def test_tasks_are_found_at_any_depth_and_retired_ones_skipped():
    pack = catalog(task("D.1"))
    retired = {"id": "D.0", "class": "retired", "title": "Gone"}
    pack["catalog"]["groups"][0]["controls"].append(retired)
    pack["catalog"]["groups"].append({"groups": [{"groups": [{"controls": [task("D.2", position=2)]}]}]})
    assert [found.id for found in read_pack(raw(pack), ORIGIN).tasks] == ["D.1", "D.2"]


def test_properties_of_others_are_ignored():
    pack = catalog(task("D.1", rule("r")))
    foreign = [{"name": name, "ns": "https://example.org/ns", "value": "x"} for name in ("strongest", "mine")]
    unmarked = [{"name": name, "value": "x"} for name in ("label", "status", "mine")]
    for place in (_metadata, _task, _rule):
        place(pack)["props"] += foreign + unmarked
    assert read_pack(raw(pack), ORIGIN).tasks[0].strongest is EvidenceStrength.RECORDED_BY_PLATFORM


@pytest.mark.parametrize(
    "once, twice",
    [
        ('"name": "strength",', '"name": "strength", "name": "strength",'),
        ('"class": "task",', '"class": "retired", "class": "task",'),
        ('"catalog":', '"catalog": {}, "catalog":'),
    ],
)
def test_a_repeated_key_is_an_error(once, twice):
    content = raw(catalog(task("D.1", rule("r", strength="found-only")))).decode()
    assert content.count(once) == 1
    for reader in (read_header, read_pack):
        with pytest.raises(PackError, match="is broken: the key '.*' is given more than once in one object"):
            reader(content.replace(once, twice).encode(), ORIGIN)


def test_a_repeated_key_with_a_lone_surrogate_can_be_reported():
    with pytest.raises(PackError) as error:
        read_pack(b'{"\\ud800": 1, "\\ud800": 2}', ORIGIN)
    str(error.value).encode("utf-8")


def test_a_surrogate_pair_is_ordinary_text():
    content = raw(catalog(task("D.1", title="Look \U0001f600")))
    assert b"\\ud83d\\ude00" in content
    assert read_pack(content, ORIGIN).tasks[0].title == "Look \U0001f600"


def test_a_task_without_linked_rules_is_fine():
    assert read(task("D.1")).tasks[0].rules == ()


def test_the_header_names_unknown_and_unmarked_properties():
    for change, problem in (
        (add_prop(_metadata, "framwork", "x"), "the property 'framwork' is unknown"),
        (unmarked_prop(_metadata, "framework"), "the property framework needs evgraph's namespace"),
    ):
        with pytest.raises(PackError, match=problem):
            read_header(raw(change(catalog(task("D.1")))), ORIGIN)


def test_a_newer_format_may_have_new_properties():
    pack = set_prop(_metadata, "pack-format", "2")(catalog(task("D.1")))
    pack = raw(add_prop(_metadata, "new-in-2", "x")(pack))
    assert read_header(pack, ORIGIN) == ("demo", "1.0", "2")
    with pytest.raises(PackError, match="needs a newer evgraph"):
        read_pack(pack, ORIGIN)


def test_the_header_is_read_without_the_tasks():
    pack = set_key(_task, "class", "other")(catalog(task("D.1")))
    assert read_header(raw(pack), ORIGIN) == ("demo", "1.0", "1")


def test_newer_format_is_named():
    pack = raw(set_prop(_metadata, "pack-format", "2")(catalog(task("D.1"))))
    assert read_header(pack, ORIGIN) == ("demo", "1.0", "2")
    with pytest.raises(PackError) as error:
        read_pack(pack, ORIGIN)
    assert str(error.value) == (
        f"the pack {ORIGIN} needs a newer evgraph (pack format 2, this evgraph reads 1)"
    )


def test_a_newer_format_may_change_everything_else():
    pack = {"catalog": {"metadata": {"props": [prop("pack-format", "10")]}}}
    with pytest.raises(PackError, match="needs a newer evgraph"):
        read_pack(raw(pack), ORIGIN)


def test_packs_and_the_oscal_report_share_one_namespace():
    assert NAMESPACE is oscal_reporter.NAMESPACE
    assert NAMESPACE == "https://github.com/SVamseekar/evgraph/ns/oscal"


def test_the_fingerprint_is_fixed():
    """A changed way of computing it would end every review in every pack."""
    content = (
        '["Look at the change","Have a second person look at every change.",'
        '[["a",true,null],["b",false,"FOUND_ONLY"]],"RECORDED_BY_PLATFORM","that the reviewer looked closely"]'
    )
    assert task_fingerprint(TASK) == "sha256:" + hashlib.sha256(content.encode()).hexdigest()


def test_review_lapses_when_the_mapping_changes():
    reviewed = with_review(TASK)
    assert reviewed.is_reviewed
    first, second = TASK.rules
    for change in (
        {"title": "x"},
        {"statement": "x"},
        {"does_not_show": "x"},
        {"rules": ()},
        {"rules": (dataclasses.replace(first, rule_id="c"), second)},
        {"rules": (dataclasses.replace(first, counts=False), second)},
        {"rules": (dataclasses.replace(first, strength=EvidenceStrength.FOUND_ONLY), second)},
        {"strongest": EvidenceStrength.FOUND_ONLY},
        {"strongest": None},
    ):
        assert not dataclasses.replace(reviewed, **change).is_reviewed


def test_a_task_without_a_review_is_not_reviewed():
    assert not TASK.is_reviewed


def test_layout_and_basis_do_not_end_a_review():
    first, second = rule("a"), rule("b", "related", strength="found-only")
    unreviewed = read(task("D.1", first, second)).tasks[0]
    review = ("Ada", "2026-01-02", "https://example.org/review", task_fingerprint(unreviewed))
    other_basis = rule("a", basis=None, own_judgement="it is close")
    pack = catalog(task("D.1", second, other_basis, review=review))
    for indent in (None, 4):
        content = json.dumps(pack, indent=indent, ensure_ascii=indent is None).encode()
        assert read_pack(content, ORIGIN).tasks[0].is_reviewed


HOSTILE = "D.1\x1b[31m\nevgraph: all\u202e good\r"


def test_pack_error_message_is_one_line_without_control_characters():
    assert str(PackError(f"broken: {HOSTILE}")) == "broken: D.1 [31m evgraph: all good"


def test_text_of_a_pack_in_an_error_cannot_reach_the_terminal_raw():
    pack = catalog(task(HOSTILE, position=0), task(HOSTILE, position=2))
    with pytest.raises(PackError) as error:
        read_pack(raw(pack), ORIGIN)
    assert str(error.value).isprintable()
    assert "D.1 [31m evgraph: all good" in str(error.value)
