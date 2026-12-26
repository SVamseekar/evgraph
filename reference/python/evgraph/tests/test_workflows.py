import pytest
from growth import read_fast

from evgraph.adapters._security_tools import DEPENDENCIES, Use
from evgraph.adapters._workflows import (
    MAX_LENGTH,
    MAX_STEPS,
    MAX_TEXT,
    fits,
    is_scheduled,
    job_fits,
    load_workflow,
    osv_callers,
    osv_result,
    recorded_steps,
    tools_in_workflow,
)

CODEQL = {"uses": "github/codeql-action/analyze@v4"}
SCRIPT = {"run": "bandit -r a\necho x"}


def flow(steps, **job):
    return {"jobs": {"scan": {"runs-on": "ubuntu-latest", "steps": steps, **job}}}


def found(steps, **job):
    return [
        (number, use.tool, "other code" if use.other_code else use.clear)
        for number, use in tools_in_workflow(flow(steps, **job)).get("scan", [])
    ]


def checkout(**inputs):
    return {"uses": "actions/checkout@v7", "with": inputs}


# --- the file ---


def test_words_stay_words():
    text = "on: push\nname: 1.10\njobs:\n  1:\n    x: [yes, 2026-12-26, 0x1F, 1:30, 1e3, null, ~, '']\n"
    assert load_workflow(text) == {
        "on": "push",
        "name": "1.10",
        "jobs": {"1": {"x": ["yes", "2026-12-26", "0x1F", "1:30", "1e3", None, None, ""]}},
    }


@pytest.mark.parametrize("text", [
    "",
    "a: b: c",
    "jobs: 3",
    "- a",
    "jobs: {}\n---\njobs: {}\n",
    "jobs: {}\n? [a]\n: b\n",
    "jobs: {}\n? {a: b}\n: c\n",
    "jobs: {}\njobs: {}\n",  # GitHub refuses a key that is there twice
    "jobs: {a: {}}\nx: *nothing\n",
    'jobs: {}\nx: "\\UFFFFFFFF"\n',
    "jobs: {}\nx: \x00\n",
    "%YAML 9" + "9" * 5000 + ".1\n---\njobs: {}\n",
    "jobs: {}\nx: &a !!str {!!value x: *a}\n",
    *("jobs: {}\nx: " + piece * 20_000 for piece in ("[", "{a: ", "- ", "? ", "!!str ", "&a ")),
])
def test_a_text_that_is_no_workflow(text):
    assert load_workflow(text) is None


@pytest.mark.parametrize("value", [
    "!!int 1",
    "!!float 1",
    "!!bool yes",
    "!!binary eA==",
    "!!timestamp 2026-12-26",
    "!!set {a}",
    "!!omap [a: b]",
    "!!python/object:os.system {}",
    "!!python/name:os.system ''",
    "!own x",
])
def test_a_tag_that_asks_for_another_type_is_not_read(value):
    assert load_workflow(f"jobs: {{}}\nx: {value}\n") is None


@pytest.mark.parametrize("value", ["1" + ":1" * 50_000, "9" * 100_000, "0x" + "f" * 100_000, "1e999999999"])
def test_a_huge_number_stays_text(value):
    assert load_workflow(f"jobs: {{}}\nx: {value}\n")["x"] == value


def test_merge_keys_are_refused_before_they_grow():
    lines = ["a0: &a0 {x: y}"]
    lines += [f"a{i}: &a{i} {{<<: [{', '.join([f'*a{i - 1}'] * 9)}], k{i}: v}}" for i in range(1, 30)]
    assert load_workflow("\n".join([*lines, "jobs: {}"])) is None
    assert load_workflow("b: &b {x: y}\njobs: {a: {<<: *b}}\n") is None


def test_an_anchor_that_holds_itself():
    workflow = load_workflow("&a\njobs: *a\nsteps: &s [*s, {uses: *s, name: *s, run: *s, with: *a}]\n")
    assert tools_in_workflow(workflow) == {}
    assert osv_callers(workflow) == {}
    assert recorded_steps(workflow, "o/r", "steps", recorded("x")) is None


def test_a_file_with_too_many_steps_is_not_read():
    steps = "&s [" + "{run: x}," * 300 + "]"
    jobs = "".join(f"  j{i}: {{steps: *s}}\n" for i in range(300))
    assert load_workflow(f"x: {steps}\njobs:\n{jobs}") is None  # 90,000 steps from 9 KB


def test_the_most_steps():
    def text(count):
        return "jobs: {a: {steps: [" + "x," * count + "]}}"

    assert load_workflow(text(MAX_STEPS)) is not None
    assert load_workflow(text(MAX_STEPS + 1)) is None


def test_the_longest_file():
    text = "jobs: {}\n#"
    assert load_workflow(text + "x" * (MAX_LENGTH - len(text))) is not None
    assert load_workflow(text + "x" * (MAX_LENGTH - len(text) + 1)) is None


@pytest.mark.parametrize("job", [
    "{{steps: [{0}]}}".format(", ".join(["{run: *t}"] * 20)),
    "{{steps: [{0}]}}".format(", ".join(["{uses: x, with: {args: *t}}"] * 20)),
    "{{steps: [{0}]}}".format(", ".join(["{uses: x, with: {*t : x}}"] * 20)),
    "{name: *t}",
    "{uses: x, with: {scan-args: *t}}",
])
def test_a_long_text_that_is_used_many_times_is_not_read(job):
    text = f"x: &t {'y' * (MAX_TEXT // 50)}\njobs:\n"
    assert load_workflow(text + f"  a: &j {job}\n") is not None
    assert load_workflow(text + f"  a: &j {job}\n" + "".join(f"  j{i}: *j\n" for i in range(50))) is None


def test_a_nested_alias_is_never_written_out():
    lines = ["a: &a [x]"]
    lines += [f"{name}: &{name} [{', '.join([f'*{before}'] * 9)}]" for before, name in zip("abcdefghi", "bcdefghij")]
    jobs = "jobs: {s: {name: *j, steps: [{uses: *j, name: *j, continue-on-error: *j}]}}"
    workflow = load_workflow("\n".join([*lines, jobs]))
    assert tools_in_workflow(workflow) == {}


@pytest.mark.parametrize("make", [
    lambda size: "x: [" + "x," * (size // 2) + "]\njobs: {}\n",
    lambda size: "x: [" + "{}," * (size // 3) + "]\njobs: {}\n",
    lambda size: "x: &a x\ny: [" + "*a," * (size // 3) + "]\njobs: {}\n",
    lambda size: "x: |\n" + " y\n" * (size // 3) + "jobs: {}\n",
    lambda size: "x: " + "y" * size + "\njobs: {}\n",
    lambda size: "x: " + "1:" * (size // 2) + "1\njobs: {}\n",
    lambda size: "jobs:\n" + "".join(f" {i}: {{}}\n" for i in range(size // 9)),
    lambda size: "[" * size,
])
def test_hostile_files_are_read_fast(make):
    read_fast(lambda size: load_workflow(make(size)), size=128_000)


@pytest.mark.parametrize("on, expected", [
    ("{schedule: [{cron: '0 0 * * *'}]}", True),
    ("[push, schedule]", True),
    ("schedule", True),
    ("push", False),
    ("{push: {branches: [schedule]}}", False),
    ("", False),
])
def test_a_schedule(on, expected):
    assert is_scheduled(load_workflow(f"on: {on}\njobs: {{}}\n")) is expected


# --- the tools of a file ---


@pytest.mark.parametrize("steps, job, expected", [
    ([CODEQL], {}, [(0, "CodeQL", True)]),
    ([{"uses": "github/codeql-action/upload-sarif@v4"}], {}, []),
    ([{**CODEQL, "continue-on-error": "true"}], {}, [(0, "CodeQL", False)]),
    ([{**CODEQL, "continue-on-error": "false"}], {}, [(0, "CodeQL", True)]),
    ([CODEQL], {"continue-on-error": "${{ x }}"}, [(0, "CodeQL", False)]),
    ([SCRIPT], {}, [(0, "Bandit", True)]),
    ([SCRIPT], {"runs-on": "windows-latest"}, [(0, "Bandit", False)]),
    ([SCRIPT], {"runs-on": "${{ matrix.os }}"}, [(0, "Bandit", False)]),
    ([SCRIPT], {"runs-on": "self-hosted"}, [(0, "Bandit", False)]),  # can be Windows
    ([SCRIPT], {"runs-on": "macos-latest"}, [(0, "Bandit", True)]),
    ([{**SCRIPT, "shell": "bash"}], {"runs-on": "windows-latest"}, [(0, "Bandit", True)]),
    ([{**SCRIPT, "shell": "bash {0}"}], {}, [(0, "Bandit", False)]),
    ([SCRIPT], {"defaults": {"run": {"shell": "pwsh"}}}, [(0, "Bandit", False)]),
    ([{"run": "bandit -r a\nbandit -r a"}], {}, [(0, "Bandit", True)]),
    ([None, "x", {"run": ["x"]}, {"uses": ["a"]}, {"with": "x"}], {}, []),
])
def test_steps_that_name_a_tool(steps, job, expected):
    assert found(steps, **job) == expected


def test_the_shell_of_the_workflow():
    assert tools_in_workflow({**flow([SCRIPT]), "defaults": {"run": {"shell": "pwsh"}}})["scan"][0][1].clear is False


@pytest.mark.parametrize("step, other", [
    (checkout(), False),
    (checkout(ref=""), False),
    (checkout(ref="${{ github.sha }}"), False),
    (checkout(repository="${{ github.repository }}"), False),
    (checkout(repository="a/b", path="b"), False),  # beside the main folder
    (checkout(ref="main"), True),
    (checkout(ref=["main"]), True),
    (checkout(ref="${{ github.ref }}"), True),  # the newest commit of the branch, not the one of the run
    (checkout(repository="a/b"), True),
    (checkout(repository="${{ github.repository_owner }}/b"), True),
    ({"uses": "Actions/Checkout@v7", "with": {"Ref": "main"}}, True),
    ({"run": "git fetch\ngit checkout main"}, True),
    ({"run": "git switch main"}, True),
    ({"run": "git pull"}, True),
    ({"run": "gh pr checkout 3"}, True),
    ({"run": "git status"}, False),
    (checkout(ref="main", path="b"), True),
    ({"run": "git checkout HEAD^2", "if": "${{ github.event_name == 'pull_request' }}"}, False),
    ({**checkout(ref="main"), "if": "github.event_name == 'pull_request'"}, False),
    ({"run": "git checkout HEAD^2", "if": "github.event_name == 'pull_request' || true"}, True),
    ({"run": "git checkout main", "if": "github.event_name != 'pull_request'"}, True),
])
def test_a_job_that_checks_out_other_code(step, other):
    assert found([step, CODEQL]) == [(1, "CodeQL", "other code" if other else True)]


def test_only_the_job_that_checks_out_other_code_counts():
    workflow = flow([CODEQL])
    workflow["jobs"]["other"] = {"steps": [checkout(ref="main")]}
    assert tools_in_workflow(workflow)["scan"][0][1].other_code is False


# --- GitHub's record ---


@pytest.mark.parametrize("written, record, expected", [
    ("Ubuntu ${{ m.v }} ${{ m.s }}", "Ubuntu 3.15", True),
    ("a", "a", True),
    ("a", "ab", False),
    ("${{ x }}", "", True),
    ("a ${{ x }} b", "a b", True),
    ("a${{ x }}b${{ y }}c", "a1b2c", True),
    ("a${{ x }}b${{ y }}c", "a1c", False),
    ("ab${{ x }}ba", "aba", False),
])
def test_names(written, record, expected):
    assert fits(written, record) is expected


@pytest.mark.parametrize("job, record, expected", [
    ({}, "scan", True),
    ({"name": "Scan"}, "Scan", True),
    ({"name": "Scan"}, "scan", False),
    ({"strategy": {}}, "scan (linux, 3.12)", True),
    ({}, "scan (linux, 3.12)", False),
    ({"name": "Scan ${{ matrix.os }}", "strategy": {}}, "Scan linux", True),
])
def test_names_of_jobs(job, record, expected):
    assert job_fits("scan", job, record) is expected


def recorded(*names):
    return [
        {"name": name, "conclusion": "success", "status": "completed", "number": number}
        for number, name in enumerate(names, 1)
    ]


def test_steps_are_found_in_order():
    workflow = flow([
        {"uses": "actions/checkout@v7"},
        {"name": "Scan", "run": "x"},
        {"run": "make it\nmake that"},
        {"uses": "$/.github/actions/x"},
    ])
    record = recorded(
        "Set up job", "Run actions/checkout@v7", "Scan", "Run make it", "Run o/r/.github/actions/x@abc", "Post Scan",
        "Complete job",
    )
    assert recorded_steps(workflow, "o/r", "scan", record) == ("scan", record[1:5])
    assert recorded_steps(workflow, "O/R", "scan", record) == ("scan", record[1:5])
    assert recorded_steps(workflow, "o/r", "other", record) is None
    assert recorded_steps(workflow, "o/r", "scan", record[:4]) is None
    assert recorded_steps(workflow, "o/r", "scan", []) is None


def test_two_jobs_that_fit_are_no_answer():
    workflow = {"jobs": {key: {"name": "Scan", "steps": [{"name": "x", "run": "y"}]} for key in "ab"}}
    assert recorded_steps(workflow, "o/r", "Scan", recorded("Set up job", "x", "Complete job")) is None


def test_steps_that_fit_twice_are_no_answer():
    record = recorded("Set up job", "x", "Complete job")
    assert recorded_steps(flow([{"name": "${{ x }}", "run": "y"}]), "o/r", "scan", record) is None


def test_a_job_without_steps_is_no_answer():
    assert recorded_steps(flow([]), "o/r", "scan", recorded("Set up job")) is None


def test_hostile_names_are_read_fast():
    read_fast(lambda size: fits("${{x}}a" * (size // 7), "a" * size + "b"))
    read_fast(lambda size: fits("${{" * (size // 3), "a"))


@pytest.mark.parametrize("name", [
    lambda i: "${{ x }}",
    lambda i: "a" * (i % 70) + "${{ x }}" + "a" * (i // 70),  # every name differs, and every one fits
])
@pytest.mark.parametrize("per_job", [1, 500])
def test_hostile_files_are_matched_fast(name, per_job):
    record = recorded(*["a" * 200] * 1000)

    def match(size):
        steps = [{"name": name(i), "run": "x"} for i in range(size)]
        jobs = {}
        for start in range(0, size, per_job):
            jobs[str(start)] = {"name": "${{ x }}", "steps": [*steps[start : start + per_job - 1], {"name": "b"}]}
        assert recorded_steps({"jobs": jobs}, "o/r", "scan", record) is None

    read_fast(match, size=MAX_STEPS)


# --- OSV-Scanner's reusable workflow ---

REUSABLE = "google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml@v2"


@pytest.mark.parametrize("job, expected", [
    ({"uses": REUSABLE}, Use("OSV-Scanner", DEPENDENCIES, True)),
    ({"uses": REUSABLE.replace(".yml", "-pr.yml")}, Use("OSV-Scanner", DEPENDENCIES, True)),
    ({"uses": REUSABLE, "with": {"scan-args": "-r\n./"}}, Use("OSV-Scanner", DEPENDENCIES, True)),
    ({"uses": REUSABLE, "with": {"ref": "x"}}, Use("OSV-Scanner", DEPENDENCIES, True, True)),
    ({"uses": REUSABLE, "with": {"download-artifact": "x"}}, Use("OSV-Scanner", DEPENDENCIES, True, True)),
    ({"uses": REUSABLE, "continue-on-error": "true"}, Use("OSV-Scanner", DEPENDENCIES, False)),
    ({"uses": REUSABLE, "with": {"scan-args": "--help"}}, None),
    ({"uses": "x/y/.github/workflows/z.yml@v1"}, None),
    ({"uses": [REUSABLE]}, None),
    (None, None),
])
def test_osv_callers(job, expected):
    assert osv_callers({"jobs": {"a": job}}) == ({"a": expected} if expected else {})


@pytest.mark.parametrize("scan, control, expected", [
    ("success", "skipped", ("success", True)),
    ("success", "success", ("success", True)),
    ("success", "failure", ("failure", True)),
    ("success", "cancelled", ("success", False)),
    ("success", None, ("success", False)),
    ("skipped", "skipped", ("skipped", False)),
    (None, None, (None, False)),
])
def test_osv_result(scan, control, expected):
    named = {"Run scanner": scan, "Check that the scan completed": control}
    assert osv_result([{"name": name, "conclusion": value} for name, value in named.items() if value]) == expected
