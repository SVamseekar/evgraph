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


# The agreed mapping: the strongest evidence a repository can show for each task, the question it is
# shown under, and its place there. Written by hand from the mapping, never from the pack. A task that
# cannot be seen in a repository has none of the three.
MAPPING = {
    "PO.1.1": (None, None, None),
    "PO.1.2": (F, "decisions-written-down", 2),
    "PO.1.3": (None, None, None),
    "PO.2.1": (R, "who-changed-the-code", 4),
    "PO.2.2": (None, None, None),
    "PO.2.3": (None, None, None),
    "PO.3.1": (R, "scanned-and-tested", 4),
    "PO.3.2": (R, "how-it-was-built", 2),
    "PO.3.3": (R, "scanned-and-tested", 1),
    "PO.4.1": (R, "scanned-and-tested", 5),
    "PO.4.2": (R, "scanned-and-tested", 6),
    "PO.5.1": (R, "how-it-was-built", 3),
    "PO.5.2": (None, None, None),
    "PS.1.1": (R, "who-changed-the-code", 1),
    "PS.2.1": (R, "users-can-check", 1),
    "PS.3.1": (R, "users-can-check", 2),
    "PS.3.2": (R, "users-can-check", 3),
    "PW.1.1": (F, "decisions-written-down", 3),
    "PW.1.2": (X, "decisions-written-down", 4),
    "PW.1.3": (None, None, None),
    "PW.2.1": (R, "decisions-written-down", 1),
    "PW.4.1": (R, "how-it-was-built", 1),
    "PW.4.2": (None, None, None),
    "PW.4.4": (R, "scanned-and-tested", 2),
    "PW.5.1": (X, "scanned-and-tested", 8),
    "PW.6.1": (F, "how-it-was-built", 4),
    "PW.6.2": (F, "how-it-was-built", 5),
    "PW.7.1": (R, "who-changed-the-code", 3),
    "PW.7.2": (R, "who-changed-the-code", 2),
    "PW.8.1": (R, "scanned-and-tested", 7),
    "PW.8.2": (R, "scanned-and-tested", 3),
    "PW.9.1": (None, None, None),
    "PW.9.2": (F, "decisions-written-down", 5),
    "RV.1.1": (R, "vulnerability-found", 2),
    "RV.1.2": (R, "vulnerability-found", 3),
    "RV.1.3": (X, "vulnerability-found", 1),
    "RV.2.1": (X, "vulnerability-found", 4),
    "RV.2.2": (R, "vulnerability-found", 5),
    "RV.3.1": (None, None, None),
    "RV.3.2": (None, None, None),
    "RV.3.3": (None, None, None),
    "RV.3.4": (None, None, None),
}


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


def test_tasks_match_the_agreed_mapping():
    assert {t.id: (t.strongest, t.question_id, t.position) for t in PACK.tasks} == MAPPING
    assert Counter(strongest for strongest, _, _ in MAPPING.values()) == {R: 21, X: 4, F: 5, None: 12}


def test_only_the_review_task_has_linked_rules():
    assert {t.id: [(link.rule_id, link.counts) for link in t.rules] for t in PACK.tasks if t.rules} == {
        "PW.7.2": [
            ("change-reviewed-by-second-person", True),
            ("code-analysis-ran-on-release", True),
            ("approval-covers-merged-code", False),
        ]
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
    named = re.compile(r"(?<![a-z])(ssdf|nist)(?![a-z])", re.IGNORECASE)
    assert named.search("import evgraph_ssdf") and named.search("NIST SP 800-218")
    assert not named.search("deterministic")
    assert [str(path) for path in files if named.search(path.read_text(encoding="utf-8"))] == []
