import sys

import pytest
from pack_files import catalog, prop, raw, rule, task

from evgraph import load_framework as exported_load_framework
from evgraph.packs import PACK_GROUP, PackError, check_rules, choose_pack, load_framework, read_pack
from evgraph.packs.discovery import installed_files as real_installed_files
from evgraph.packs.oscal import read_framework
from evgraph_core import EvidenceStrength


def files(*versions, framework="demo"):
    return [
        (f"p/{framework}-{v}.json", raw(catalog(task("D.1"), framework=framework, version=v)))
        for v in versions
    ]


def newer_format(version):
    content = catalog(task("D.1"), version=version)
    content["catalog"]["metadata"]["props"][0] = prop("pack-format", "2")
    return (f"p/demo-{version}.json", raw(content))


# choosing


@pytest.mark.parametrize("name", ["none", "None", "NONE"])
def test_none_chooses_nothing_and_looks_at_no_file(name):
    assert choose_pack(name, [("q/x.json", b"{")]) is None


def test_nothing_installed_and_nothing_named_chooses_nothing():
    assert choose_pack(None, []) is None


def test_one_framework_gives_its_newest_version():
    pack = choose_pack(None, files("1.0", "1.1"))
    assert (pack.framework, pack.version, pack.origin) == ("demo", "1.1", "p/demo-1.1.json")


@pytest.mark.parametrize(
    "older, newer",
    [
        ("1.9", "1.10"),
        ("1", "1.0"),
        ("1.1-draft", "1.1"),
        ("1.0", "1.1"),
        ("1.draft", "1.0"),
        ("1.alpha", "1.Beta"),
        ("9" * 5000, "1" + "0" * 5000),
    ],
)
def test_versions_have_one_order(older, newer):
    for installed in (files(older, newer), files(newer, older)):
        assert choose_pack(None, installed).version == newer


def test_several_frameworks_need_a_name():
    with pytest.raises(PackError) as error:
        choose_pack(None, [*files("1.0", framework="other"), *files("1.0", "1.1")])
    assert str(error.value) == (
        "several frameworks are installed: demo, other. Choose one with --framework NAME."
    )


def test_without_a_name_every_header_must_be_readable():
    with pytest.raises(PackError, match="q/x.json"):
        choose_pack(None, [*files("1.0"), ("q/x.json", b"{")])


def test_broken_file_of_another_framework_does_not_matter_when_one_is_named():
    assert choose_pack("demo", [*files("1.0"), ("q/x.json", b"{")]).framework == "demo"


def broken(change):
    """A 2.0 pack of demo with a header that cannot be read, although its framework can."""
    content = catalog(task("D.1"), version="2.0")
    change(content["catalog"]["metadata"]["props"])
    return ("q/broken.json", raw(content))


def drop_version(props):
    props[:] = [entry for entry in props if entry["name"] != "framework-version"]


def add_unknown(props):
    props.append(prop("frame-work", "x"))


def unmark_framework(props):
    del props[1]["ns"]


@pytest.mark.parametrize("change", [drop_version, add_unknown, unmark_framework])
def test_broken_file_of_the_named_framework_is_an_error(change):
    for name in ("demo", "DEMO"):
        with pytest.raises(PackError, match="the pack q/broken.json is broken"):
            choose_pack(name, [*files("1.0"), broken(change)])


def repeated_key_in_a_task():
    origin, content = broken(lambda props: None)
    return (origin, content.replace(b'"class": "task"', b'"class": "task", "class": "task"'))


def entry_that_is_no_object():
    return broken(lambda props: props.insert(0, "x"))


def spaces_around_the_name():
    return broken(lambda props: props[1].update(value=" demo "))


@pytest.mark.parametrize("make", [repeated_key_in_a_task, entry_that_is_no_object, spaces_around_the_name])
def test_the_name_of_a_broken_file_is_read_despite_other_faults(make):
    with pytest.raises(PackError, match="the pack q/broken.json is broken"):
        choose_pack("demo", [*files("1.0"), make()])


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"\xff\xfe",
        b"[" * 100_000,
        b"9" * 5000,
        b"[]",
        b'{"catalog": []}',
        b'{"catalog": {"metadata": 3}}',
        b'{"catalog": {"metadata": {"props": 3}}}',
        b'{"catalog": {"metadata": {"props": [null, {"name": "framework", "value": 3}]}}}',
    ],
)
def test_a_file_without_a_readable_name_does_not_stop_a_named_framework(content):
    assert read_framework(content) is None
    assert choose_pack("demo", [*files("1.0"), ("q/x.json", content)]).version == "1.0"


def test_asked_version_is_used_beside_a_broken_file_of_the_framework():
    assert choose_pack("demo@1.0", [broken(drop_version), *files("1.0")]).version == "1.0"


def test_version_that_is_not_found_reports_the_broken_file_of_the_framework():
    with pytest.raises(PackError, match="the pack q/broken.json is broken"):
        choose_pack("demo@2.0", [*files("1.0"), broken(drop_version)])


def test_broken_file_of_another_named_framework_does_not_matter():
    installed = [*files("1.0", framework="other"), broken(drop_version)]
    assert choose_pack("other", installed).framework == "other"


def test_named_framework_and_version():
    installed = [*files("1.0", "1.1"), *files("2.0", framework="other")]
    assert choose_pack("demo", installed).version == "1.1"
    assert choose_pack("demo@1.0", installed).version == "1.0"
    assert choose_pack("other", installed).version == "2.0"


def test_case_does_not_matter():
    assert choose_pack("DEMO@1.0", files("1.0")).version == "1.0"
    assert choose_pack("demo@1.0-RC", files("1.0-rc")).version == "1.0-rc"
    assert choose_pack("demo@1.0-rc", files("1.0-RC")).version == "1.0-RC"


@pytest.mark.parametrize(
    "name, installed, message",
    [
        ("x", files("1.1", "1.0"), 'no framework "x" is installed. Installed: demo 1.0, demo 1.1.'),
        ("demo@2", files("1.0"), 'no framework "demo@2" is installed. Installed: demo 1.0.'),
        ("demo@1", files("1.0"), 'no framework "demo@1" is installed. Installed: demo 1.0.'),
        ("x", [], 'no framework "x" is installed. Installed: none.'),
        (
            "x",
            [("q/x.json", b"{"), *files("1.0"), ("r/y.json", b"[]")],
            'no framework "x" is installed. Installed: demo 1.0. Could not be read: q/x.json, r/y.json.',
        ),
    ],
)
def test_framework_that_is_not_installed(name, installed, message):
    with pytest.raises(PackError) as error:
        choose_pack(name, installed)
    assert str(error.value) == message


@pytest.mark.parametrize("name", ["", "demo@", "@1.0", "@", "demo@1.0@2", "demo@@1.0"])
def test_name_written_wrongly(name):
    with pytest.raises(PackError) as error:
        choose_pack(name, files("1.0"))
    assert str(error.value) == "write --framework NAME or --framework NAME@VERSION"


@pytest.mark.parametrize(
    "name, versions",
    [(None, ("1.0", "1.0")), ("demo", ("1.0", "1.0")), ("demo@1.0", ("1.0", "1.0")), (None, ("1.1", "1.01"))],
)
def test_chosen_version_installed_twice_names_both_files(name, versions):
    installed = [(f"{package}/demo.json", files(v)[0][1]) for package, v in zip("ab", versions)]
    with pytest.raises(PackError) as error:
        choose_pack(name, installed)
    assert "a/demo.json and b/demo.json" in str(error.value)


def test_a_version_that_is_not_chosen_may_be_installed_twice():
    assert choose_pack(None, [*files("1.0"), *files("1.0"), *files("1.1")]).version == "1.1"


def test_newest_version_that_needs_a_newer_evgraph_is_an_error():
    with pytest.raises(PackError, match="needs a newer evgraph"):
        choose_pack(None, [*files("1.0"), newer_format("2.0")])
    assert choose_pack("demo@1.0", [*files("1.0"), newer_format("2.0")]).version == "1.0"


# check_rules


class Rule_:
    def __init__(self, id, strength=EvidenceStrength.RECORDED_BY_PLATFORM):
        self.id = id
        self.evidence_strength = strength


def pack_linking(rule_id, **changes):
    return read_pack(raw(catalog(task("D.1", rule(rule_id, **changes)))), "demo_pack/demo.json")


@pytest.mark.parametrize(
    "link, rules",
    [
        ({}, [Rule_("r"), Rule_("other"), Rule_("other")]),
        ({}, [Rule_("r", EvidenceStrength.FOUND_ONLY)]),
        ({"strength": "found-only"}, [Rule_("r")]),
        ({"strength": "found-only"}, [Rule_("r", EvidenceStrength.FOUND_ONLY)]),
    ],
)
def test_rules_that_hold_what_the_pack_links(link, rules):
    check_rules(pack_linking("r", **link), rules)


@pytest.mark.parametrize(
    "link, rules, problem",
    [
        ({}, [Rule_("other")], "the rule 'r' is not installed"),
        ({}, [Rule_("r"), Rule_("r")], "the rule 'r' is registered more than once"),
        ({}, [Rule_("r", None)], "the rule 'r' states no evidence strength"),
        (
            {"strength": "recorded-by-platform"},
            [Rule_("r", EvidenceStrength.CROSS_CHECKED)],
            "the rule 'r' is weaker than the link says",
        ),
        ({"use": "related"}, [], "the rule 'r' is not installed"),
        ({}, [Rule_("r", "strong")], "rule 'r': evidence_strength must be an EvidenceStrength"),
    ],
)
def test_rule_problems_name_pack_and_task(link, rules, problem):
    with pytest.raises(PackError) as error:
        check_rules(pack_linking("r", **link), rules)
    assert str(error.value).startswith("the pack demo_pack/demo.json is broken: D.1: ")
    assert problem in str(error.value)


# loading


def install(monkeypatch, installed, rules):
    monkeypatch.setattr("evgraph.packs.discovery.installed_files", lambda: installed)
    monkeypatch.setattr("evgraph.packs.discovery.discover_rules", lambda: rules)


def test_load_framework_chooses_and_checks_the_rules(monkeypatch):
    linked = [("p/demo.json", raw(catalog(task("D.1", rule("r")))))]
    install(monkeypatch, linked, [Rule_("r")])
    assert load_framework().framework == "demo"
    assert load_framework("demo@1.0").version == "1.0"
    install(monkeypatch, linked, [])
    with pytest.raises(PackError, match="not installed"):
        load_framework()
    assert exported_load_framework is load_framework


def test_load_framework_none_does_not_look_for_files(monkeypatch):
    def fail():
        raise AssertionError("files were read")

    monkeypatch.setattr("evgraph.packs.discovery.installed_files", fail)
    assert load_framework("None") is None


def test_load_framework_without_packs_does_not_load_rules(monkeypatch):
    def fail():
        raise AssertionError("rules were loaded")

    monkeypatch.setattr("evgraph.packs.discovery.discover_rules", fail)
    assert load_framework() is None


# installed packages


def distribution(root, name, *entry_points):
    info = root / f"{name}-0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 0\n")
    lines = "".join(f"{key} = {value}\n" for key, value in entry_points)
    (info / "entry_points.txt").write_text(f"[{PACK_GROUP}]\n{lines}")


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(tmp_path)
    yield tmp_path
    for name in [name for name in sys.modules if name.split(".")[0] in ("demo_pack", "demo_module")]:
        del sys.modules[name]


def test_installed_package_is_found(site):
    package = site / "demo_pack"
    (package / "below").mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "demo.json").write_bytes(b"{}")
    (package / "notes.txt").write_text("not a pack")
    (package / "below" / "deeper.json").write_bytes(b"{}")
    (package / "folder.json").mkdir()
    distribution(site, "demo_pack", ("demo", "demo_pack"), ("again", "demo_pack"))
    found = [entry for entry in real_installed_files() if entry[0].startswith("demo_pack/")]
    assert found == [("demo_pack/demo.json", b"{}")]


@pytest.mark.parametrize(
    "module, source",
    [
        ("demo_pack", None),
        ("demo_pack", "raise RuntimeError('no')"),
        ("demo_module", ""),
        ("not a module", None),
    ],
)
def test_entry_point_that_cannot_be_read_is_named(site, module, source):
    if source is not None and module == "demo_pack":
        (site / module).mkdir()
        (site / module / "__init__.py").write_text(source)
    elif source is not None:
        (site / f"{module}.py").write_text(source)
    distribution(site, "demo_pack", ("broken", module))
    with pytest.raises(PackError, match=f"entry point 'broken = {module}'"):
        real_installed_files()


def test_version_in_the_list_of_installed_ones_stays_on_one_line():
    files = [("demo/demo.json", raw(catalog(task("D.1"), version="1.0\x1b[31m\nx")))]
    with pytest.raises(PackError) as error:
        choose_pack("nope", files)
    assert str(error.value).isprintable()
    assert "Installed: demo 1.0 [31m x." in str(error.value)
