import ast
import copy
import json
import re
from collections import Counter
from importlib import resources
from pathlib import Path

import jsonschema

from evgraph.packs import load_framework, read_pack
from evgraph_core import EvidenceStrength

R = EvidenceStrength.RECORDED_BY_PLATFORM
X = EvidenceStrength.CROSS_CHECKED
F = EvidenceStrength.FOUND_ONLY

PACKAGE = resources.files("evgraph_ssdf")
RAW = PACKAGE.joinpath("ssdf-1.1.json").read_bytes()
PACK = read_pack(RAW, "evgraph_ssdf/ssdf-1.1.json")

DATA = Path(__file__).parent / "data"
NIST = json.loads((DATA / "nist-ssdf-1.1.json").read_text(encoding="utf-8"))

PACKAGES = Path(__file__).resolve().parents[2]
ENGINE = ("evgraph-core", "evgraph-rules", "evgraph", "evgraph-cli")


def ids_under(question_id):
    tasks = [task for task in PACK.tasks if task.question_id == question_id]
    return [task.id for task in sorted(tasks, key=lambda task: task.position)]


def controls(holder):
    for control in holder.get("controls", []):
        yield control
        yield from controls(control)
    for group in holder.get("groups", []):
        yield from controls(group)


def schema_errors(document):
    text = (DATA / "oscal-catalog-schema-1.2.3.json").read_text(encoding="utf-8")
    # Python's re does not know these two classes. Every id in the pack is ASCII.
    schema = json.loads(text.replace(r"\\p{L}", "[a-zA-Z]").replace(r"\\p{N}", "[0-9]"))
    return list(jsonschema.Draft7Validator(schema).iter_errors(document))


def test_statements_are_nists_own_words():
    assert {t.id: t.statement for t in PACK.tasks} == NIST["statements"]
    assert len(PACK.tasks) == 42


def test_strengths_match_the_agreed_mapping():
    assert Counter(t.strongest for t in PACK.tasks) == {R: 21, X: 4, F: 5, None: 12}


def test_unseen_tasks():
    assert {t.id for t in PACK.tasks if t.strongest is None} == {
        "PO.1.1",
        "PO.1.3",
        "PO.2.2",
        "PO.2.3",
        "PO.5.2",
        "PW.1.3",
        "PW.4.2",
        "PW.9.1",
        "RV.3.1",
        "RV.3.2",
        "RV.3.3",
        "RV.3.4",
    }


def test_order_under_the_first_question():
    assert ids_under("who-changed-the-code") == ["PS.1.1", "PW.7.2", "PW.7.1", "PO.2.1"]


def test_only_the_review_task_has_linked_rules():
    assert {t.id: [(link.rule_id, link.counts) for link in t.rules] for t in PACK.tasks if t.rules} == {
        "PW.7.2": [("change-reviewed-by-second-person", True), ("code-analysis-ran-on-release", True)]
    }


def test_cited_nist_examples_exist():
    cited = [
        (task.id, example)
        for task in PACK.tasks
        for link in task.rules
        for example in re.findall(r"NIST example (\S+)", link.basis)
    ]
    assert cited == [("PW.7.2", "PW.7.2.1"), ("PW.7.2", "PW.7.2.4")]
    for task_id, example in cited:
        assert example in NIST["examples"][task_id]


def test_retired_numbers_say_where_they_moved():
    catalog = json.loads(RAW)["catalog"]
    retired = [control for control in controls(catalog) if control["class"] == "retired"]
    assert {c["id"]: [link["href"] for link in c["links"] if link["rel"] == "moved-to"] for c in retired} == {
        "PW.3": ["#PW.4"],
        "PW.3.1": ["#PO.1.3"],
        "PW.3.2": ["#PW.4.4"],
        "PW.4.3": ["#PW.1.3"],
        "PW.4.5": ["#PW.4.1", "#PW.4.4"],
        "PW.5.2": ["#PW.5.1"],
    }
    assert all({"name": "status", "value": "withdrawn"} in control["props"] for control in retired)


def test_file_passes_the_oscal_schema():
    document = json.loads(RAW)
    assert schema_errors(document) == []

    broken = copy.deepcopy(document)
    next(controls(broken["catalog"]))["id"] = "5.1"
    assert schema_errors(broken) != []


def test_nothing_is_marked_as_reviewed():
    assert not any(task.is_reviewed or task.review for task in PACK.tasks)


def test_no_code_in_the_package():
    folder = Path(str(PACKAGE))
    assert [path.name for path in folder.rglob("*.py")] == ["__init__.py"]
    module = ast.parse((folder / "__init__.py").read_text(encoding="utf-8"))
    assert ast.get_docstring(module)
    assert len(module.body) == 1


def test_installed_pack_is_used_by_itself():
    pack = load_framework()
    assert (pack.framework, pack.version) == ("ssdf", "1.1")


def test_engine_names_no_framework():
    # The .egg-info folders are left out: they are made from the READMEs, which may name frameworks.
    files = [
        path
        for package in ENGINE
        for path in (PACKAGES / package / "src").rglob("*")
        if path.is_file() and path.suffix != ".pyc" and ".egg-info" not in str(path)
    ]
    assert {path.relative_to(PACKAGES).parts[0] for path in files} == set(ENGINE)
    named = re.compile(r"\b(ssdf|nist)\b", re.IGNORECASE)
    assert [str(path) for path in files if named.search(path.read_text(encoding="utf-8"))] == []
