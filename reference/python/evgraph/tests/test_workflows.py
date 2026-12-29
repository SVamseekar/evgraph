import json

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
    "jobs: {'': {}}\n",  # GitHub refuses a job without an id
    "jobs: {~: {}}\n",
    "jobs: {a: {}, : {}}\n",
    'jobs: {}\nx: "\\UFFFFFFFF"\n',
    "jobs: {}\nx: \x00\n",
    "%YAML 9" + "9" * 5000 + ".1\n---\njobs: {}\n",
    "jobs: {}\nx: &a !!str {!!value x: *a}\n",
    "jobs: {}\nx: " + "[" * 21 + "]" * 21,  # deeper than any workflow, and slow to read
    "jobs: {}\nx:\n  " + "- " * 21 + "a\n",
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


def test_a_file_as_deep_as_a_workflow_can_be():
    assert load_workflow("jobs: {}\nx: " + "[" * 15 + "]" * 15) is not None


def test_the_longest_file():
    text = "jobs: {}\n#"
    assert load_workflow(text + "x" * (MAX_LENGTH - len(text))) is not None
    assert load_workflow(text + "x" * (MAX_LENGTH - len(text) + 1)) is None


@pytest.mark.parametrize("job", [
    "{{steps: [{0}]}}".format(", ".join(["{run: *t}"] * 20)),
    "{{steps: [{0}]}}".format(", ".join(["{uses: x, with: {args: *t}}"] * 20)),
    "{{steps: [{0}]}}".format(", ".join(["{uses: x, with: {*t : x}}"] * 20)),
    "{runs-on: *t}",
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
    lambda size: "x: [" + ("[" * 300 + "x," * 300 + "]" * 300 + ",") * (size // 1201) + "]\njobs: {}\n",
    lambda size: "x: [" + ("[" * 17 + "x," * 300 + "]" * 17 + ",") * (size // 635) + "]\njobs: {}\n",
])
def test_hostile_files_are_read_fast(make):
    read_fast(lambda size: load_workflow(make(size)), size=128_000)


@pytest.mark.parametrize("on, expected", [
    ("{schedule: [{cron: '0 0 * * *'}]}", True),
    ("{schedule: }", False),
    ("{schedule: []}", False),
    ("[push, schedule]", False),  # without a time, which GitHub does not accept
    ("schedule", False),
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
    ([{**SCRIPT, "shell": "bash -l {0}"}], {}, [(0, "Bandit", False)]),
    ([{**SCRIPT, "shell": "bash -leo pipefail {0}"}], {}, [(0, "Bandit", True)]),
    ([{**SCRIPT, "shell": "bash --noprofile --norc -eo pipefail {0}"}], {}, [(0, "Bandit", True)]),
    ([{"run": "bandit -r a", "shell": "bash -l {0}"}], {}, [(0, "Bandit", True)]),
    ([{"run": "bandit -r a", "shell": "pwsh"}], {}, [(0, "Bandit", True)]),
    ([{"run": "bandit -r a", "shell": "bash -n {0}"}], {}, [(0, "Bandit", False)]),  # only checks the script
    ([{"run": "bandit -r a", "shell": "bash -en {0}"}], {}, [(0, "Bandit", False)]),
    ([{"run": "bandit -r a", "shell": "cat {0}"}], {}, [(0, "Bandit", False)]),
    ([{"run": "bandit -r a", "shell": "bash -c true {0}"}], {}, [(0, "Bandit", False)]),
    ([{"run": "bandit -r a", "shell": "bash -o noexec {0}"}], {}, [(0, "Bandit", False)]),
    ([{"run": "bandit -r a", "shell": ["bash"]}], {}, [(0, "Bandit", False)]),
    ([{"run": "bandit -r a"}], {"defaults": {"run": {"shell": "cat {0}"}}}, [(0, "Bandit", False)]),
    ([SCRIPT], {"defaults": {"run": {"shell": "pwsh"}}}, [(0, "Bandit", False)]),
    ([{"run": "bandit -r a\nbandit -r a"}], {}, [(0, "Bandit", True)]),
    ([None, "x", {"run": ["x"]}, {"uses": ["a"]}, {"with": "x"}], {}, []),
])
def test_steps_that_name_a_tool(steps, job, expected):
    assert found([checkout(), *steps], **job) == [(number + 1, tool, clear) for number, tool, clear in expected]


def test_the_shell_of_the_workflow():
    assert tools_in_workflow({**flow([SCRIPT]), "defaults": {"run": {"shell": "pwsh"}}})["scan"][0][1].clear is False


@pytest.mark.parametrize("step, other", [
    (checkout(), False),
    (checkout(ref=""), False),
    (checkout(ref="${{ github.sha }}"), False),
    (checkout(repository="${{ github.repository }}"), False),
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
    ({"run": "git -C . checkout main"}, True),
    ({"run": "git -c a.b=c checkout main"}, True),
    ({"run": "git --no-pager checkout main"}, True),
    ({"run": "git \\\ncheckout main"}, True),
    ({"run": "git reset --hard origin/main"}, True),
    ({"run": "git merge origin/main"}, True),
    ({"run": "git rebase origin/main"}, True),
    ({"run": "git cherry-pick abc"}, True),
    ({"run": "git revert abc"}, True),
    ({"run": "git am x.patch"}, True),
    ({"run": "git reset --merge origin/main"}, True),
    ({"run": "git reset --keep origin/main"}, True),
    ({"run": "git reset"}, False),
    # the word after the option is its value, and not the command
    *(({"run": f"git {option} x checkout main"}, True)
      for option in ("--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env")),
    ({"run": "git worktree add . main"}, True),
    ({"run": "git archive v1 | tar -x"}, True),
    ({"run": "git archive v1 -o x.tar"}, False),
    ({"run": "git clone https://x/y ."}, True),
    ({"run": "gh repo clone x/y"}, False),  # in a folder of its own
    ({"run": "gh repo clone x/y ."}, True),
    ({"run": "git restore --source main ."}, True),
    ({"run": "git read-tree -u main"}, True),
    ({"run": "git submodule update --init --remote"}, True),
    ({"run": "git submodule update --init"}, False),
    ({"run": "git -C b checkout main"}, True),  # nothing says that b is another repository
    ({"run": 'bash -c "\ngit checkout main\n"'}, True),
    ({"run": 'bash -c "echo #1\ngit checkout main"'}, True),
    ({"run": "echo 'a # b\n'; git checkout main"}, True),
    ({"run": "echo '\n# '; git checkout main"}, True),
    ({"run": 'bash -c "echo a # b; git checkout main"'}, True),
    ({"run": "# git checkout main\nmake"}, False),
    ({"run": "git -c -C checkout main"}, True),
    ({"run": "git -C"}, False),
    ({"run": "git status"}, False),
    ({"run": "git fetch origin main"}, False),
    ({"run": "git log --merge"}, False),
    (checkout(ref="main", path="b"), True),
    ({"run": "git checkout HEAD^2", "if": "${{ github.event_name == 'pull_request' }}"}, False),
    ({**checkout(ref="main"), "if": "github.event_name == 'pull_request'"}, False),
    ({"run": "git checkout HEAD^2", "if": "github.event_name == 'pull_request' || true"}, True),
    ({"run": "git checkout main", "if": "github.event_name != 'pull_request'"}, True),
])
def test_a_job_that_checks_out_other_code(step, other):
    assert found([checkout(), step, CODEQL]) == [(2, "CodeQL", "other code" if other else True)]


@pytest.mark.parametrize("step, own", [
    (checkout(), True),
    ({"uses": "actions/checkout@v7"}, True),
    (checkout(ref="${{ github.sha }}", path="src"), True),
    (checkout(repository="${{ github.repository }}"), True),
    (checkout(repository="o/other", path="b"), False),
    ({"run": "make"}, False),
    ({**checkout(), "if": "github.event_name == 'pull_request'"}, False),
    ({**checkout(), "continue-on-error": "true"}, False),
    ({"uses": "o/checkout@v7"}, False),
])
def test_only_a_checkout_of_this_repository_brings_the_code(step, own):
    assert found([step, CODEQL, SCRIPT]) == [
        (1, "CodeQL", True if own else "other code"), (2, "Bandit", True if own else "other code")]
    assert found([CODEQL, step]) == [(0, "CodeQL", "other code")]  # it comes too late


FETCHING = [
    {"uses": "PyCQA/bandit-action@v1"},
    {"uses": "golang/govulncheck-action@v1"},
    {"uses": "golang/govulncheck-action@v1", "with": {"repo-checkout": "true"}},
    {"uses": "google/clusterfuzzlite/actions/run_fuzzers@v1"},
    {"uses": "google/oss-fuzz/infra/cifuzz/actions/run_fuzzers@master"},
]


@pytest.mark.parametrize("step", FETCHING)
def test_actions_that_fetch_the_code_themselves(step):
    assert found([step])[0][2] is True
    assert found([checkout(ref="main"), step])[0][2] == "other code"
    beside = [checkout(repository="a/b", path="b")]
    assert found([*beside, step])[0][2] is True
    assert found([*beside, {**step, "with": {**step.get("with", {}), "args": "b"}}])[0][2] == "other code"


@pytest.mark.parametrize("step", [
    {"uses": "golang/govulncheck-action@v1", "with": {"repo-checkout": "false"}},
    {"uses": "golang/govulncheck-action@v1", "with": {"repo-checkout": "FALSE"}},  # GitHub ignores the case
    {"uses": "golang/govulncheck-action@v1", "with": {"repo-checkout": "${{ inputs.x }}"}},
    {"uses": "pypa/gh-action-pip-audit@v1"},
    {"uses": "securego/gosec@v2", "with": {"args": "./..."}},
    {"uses": "snyk/actions/node@v1"},
    {"uses": "aquasecurity/trivy-action@v1", "with": {"scan-type": "fs"}},
    {"uses": "google/osv-scanner-action/osv-scanner-action@v2"},
])
def test_actions_that_need_a_checkout(step):
    assert found([step])[0][2] == "other code"
    assert found([checkout(), step])[0][2] is True


@pytest.mark.parametrize("step", [
    {"uses": "aquasecurity/trivy-action@v1", "with": {"image-ref": "nginx:latest"}},
    {"run": "trivy image nginx:latest"},
])
def test_an_image_is_never_the_released_code(step):
    assert found([checkout(), step])[0][2] == "other code"


BESIDE = [
    checkout(repository="a/b", path="b"),
    checkout(repository="a/b", path="./b/"),
    {"run": "git clone --depth 1 -b v1 https://x/b"},
    {"run": "git clone https://x/b.git"},
    {"run": "git clone -q 'https://x/y' b"},
    {"run": "gh repo clone x/b"},
    {"run": "git clone https://x/y b\ngit -C b checkout v1"},
    {"run": "git clone https://x/y /tmp/b"},
    {"run": "git clone https://x/y ../b"},
    {"run": 'git clone https://x/y "$RUNNER_TEMP/b"'},
    {"run": "git clone https://x/y ${RUNNER_TEMP}/b"},
    {"run": "git clone https://x/y ${{ runner.temp }}/b"},
    {"run": "git clone https://x/y /tmp/b\ngit -C /tmp/b checkout v1"},
    {"run": "git worktree add ../b origin/main"},
    {"run": "git worktree add --detach -b x /tmp/b origin/main"},
    {"run": "git worktree add /tmp/b origin/main && git -C /tmp/b checkout v1"},
    {"run": "git archive origin/main | tar -x -C /tmp/b"},
    {"run": "mkdir b; git archive --format=tar v1 src | tar -xC b; ls"},
    {"run": "git archive v1 | tar x --directory=b"},
]


@pytest.mark.parametrize("step", BESIDE)
@pytest.mark.parametrize("tool, other", [
    (CODEQL, False),
    ({"run": "bandit -r src"}, False),
    ({"run": "bandit -r b"}, True),
    ({"run": "cd ./b && bandit -r src"}, True),
    ({"run": "bandit -r src", "working-directory": "b/c"}, True),
    ({"uses": "aquasecurity/trivy-action@v1", "with": {"scan-type": "fs", "scan-ref": "b"}}, True),
    ({"uses": "aquasecurity/trivy-action@v1", "with": {"scan-type": "fs", "scan-ref": "${{ inputs.x }}"}}, True),
    ({"uses": "aquasecurity/trivy-action@v1", "with": {"scan-type": "fs", "severity": "${{ inputs.x }}"}}, False),
    ({"run": "bandit -r src", "working-directory": "${{ matrix.x }}"}, True),
    ({"run": "bandit -r src", "working-directory": "$X"}, True),
    ({"run": "bandit -r .."}, True),
])
def test_another_repository_beside_this_one(step, tool, other):
    """It counts if a tool is pointed at it, or if this repository is not there at all."""
    assert found([checkout(), step, tool])[0][2] == ("other code" if other else True)
    assert found([step, tool])[0][2] == "other code"


@pytest.mark.parametrize("step, other", [
    ({"uses": "github/codeql-action/init@v4", "with": {"source-root": "b"}}, True),
    ({"uses": "github/codeql-action/init@v4", "with": {"source-root": "${{ matrix.x }}"}}, True),
    ({"uses": "github/codeql-action/autobuild@v4", "with": {"working-directory": "b"}}, True),
    ({"uses": "github/codeql-action/init@v4", "with": {"languages": "${{ matrix.x }}"}}, False),
    ({"uses": "x/y@v4", "with": {"path": "b"}}, False),
])
def test_the_folder_that_codeql_reads_is_named_in_an_earlier_step(step, other):
    assert found([checkout(), BESIDE[0], step, CODEQL]) == [(3, "CodeQL", "other code" if other else True)]


def test_a_step_that_changes_another_checkout():
    steps = [checkout(), BESIDE[0], {"run": "git -C b checkout v1"}, CODEQL]
    assert found(steps) == [(3, "CodeQL", True)]
    steps[2] = {"run": "git -C c checkout v1"}
    assert found(steps) == [(3, "CodeQL", "other code")]


@pytest.mark.parametrize("target, root", [
    ("/tmp/b", "/tmp"),
    ("$RUNNER_TEMP/b", "$RUNNER_TEMP"),
    ("${RUNNER_TEMP}/b", "${{ runner.temp }}"),
    ("${{ runner.temp }}/b", "${{ Runner.Temp }}"),
    ("${{ Runner.Temp }}/b", "${{ runner['temp'] }}"),
    ("${{ runner['temp'] }}/b", "$RUNNER_TEMP"),
    ("../b", ".."),
])
def test_a_tool_that_reads_the_folder_around_a_clone(target, root):
    steps = [checkout(), {"run": f"git clone https://x/y {target}"}, {"run": f"bandit -r {root}"}]
    assert found(steps) == [(2, "Bandit", "other code")]


@pytest.mark.parametrize("clone, changed, other", [
    ("/tmp/src", "/tmp/src", False),
    ("$RUNNER_TEMP/src", "${RUNNER_TEMP}/src", False),
    ("/tmp/src", "src", True),  # not the clone, but a folder of this repository
    ("src", "/tmp/src", True),
    ("/tmp/src", "../src", True),
    ("a/tmp/b", "a", True),  # the folder around a clone belongs to this repository
    ("vendor/x", "vendor", True),
    ("vendor/x", "vendor/x", False),
    ("vendor/x", "./vendor//x/", False),
    ("vendor/x", "vendor/x/y", False),
    ("vendor/x", "vendor/xy", True),
    ("vendor/x", "vendor/$Y", True),
    ("vendor", "vendor/$Y", True),  # not certain
    ("a/tmp/b", "ab", True),
    ("b", "x/../b", True),  # not certain
])
def test_folders_of_the_same_name_in_different_places(clone, changed, other):
    script = {"run": f"git clone https://x/y {clone}\ngit -C {changed} checkout v1"}
    assert found([checkout(), script, CODEQL]) == [(2, "CodeQL", "other code" if other else True)]


def test_a_tool_that_names_a_folder_with_tmp_in_its_path():
    steps = [checkout(), {"run": "git clone https://x/y a/tmp/b"}, {"run": "bandit -r a"}]
    assert found(steps) == [(2, "Bandit", "other code")]


def test_only_a_lone_folder_option_names_the_folder_of_a_command():
    clone = {"run": "git clone https://x/y b\ngit clone https://x/z b--no-pager"}
    for options, other in (("-C b", False), ("-C b --no-pager", True), ("-c b", True), ("--no-pager", True)):
        change = {"run": f"git {options} checkout v1"}
        assert found([checkout(), clone, change, CODEQL]) == [(3, "CodeQL", "other code" if other else True)]


def test_the_working_directory_of_the_job():
    steps = [checkout(), BESIDE[0], CODEQL]
    assert found(steps, defaults={"run": {"working-directory": "b"}}) == [(2, "CodeQL", "other code")]


@pytest.mark.parametrize("path", [".", "./", "b/..", "/home/runner/work/r/r", "..", "${{ inputs.x }}", "$X", ["b"]])
def test_a_path_that_is_or_may_be_the_main_folder(path):
    assert found([checkout(), checkout(repository="a/b", path=path), CODEQL]) == [(2, "CodeQL", "other code")]
    clone = {"run": f"git clone https://x/y {path}"}
    assert found([checkout(), clone, CODEQL]) == [(2, "CodeQL", "other code")]


def test_only_the_job_that_checks_out_other_code_counts():
    workflow = flow([checkout(), CODEQL])
    workflow["jobs"]["other"] = {"steps": [checkout(ref="main")]}
    assert tools_in_workflow(workflow)["scan"][0][1].other_code is False


@pytest.mark.parametrize("make", [
    lambda size: ("bandit x", {"runs-on": "u" * size}),
    lambda size: ("bandit x", {"continue-on-error": "u" * size}),
    lambda size: ("bandit x", {"defaults": {"run": {"shell": "u" * size, "working-directory": "u" * size}}}),
    lambda size: ("bandit x\n" * (size // 5000), {}),
    lambda size: ("bandit x;\n" * (size // 20_000), {}),  # each line needs the lexer, which is slower
    lambda size: ("git " * (size // 4000), {}),
    lambda size: ("git archive x | tar -C b;" * (size // 100_000), {}),
])
def test_long_texts_of_a_job_with_many_steps_are_read_fast(make):
    def read(size):
        run, job = make(size)
        # 1,250 steps, so that only the length of the texts grows
        assert found([checkout(), checkout(repository="a/b", path="b"), *[{"run": run}] * 1250], **job) is not None

    read_fast(read)


@pytest.mark.parametrize("jobs, readable", [
    ({f"j{i}": {} for i in range(500)}, True),
    ({f"j{i}": {} for i in range(501)}, False),
    ({"a": {"name": "n" * 1000}}, True),
    ({"a": {"name": "n" * 1001}}, False),
    ({"a" * 1001: {}}, False),
])
def test_a_file_with_too_many_jobs_or_too_long_names_is_not_read(jobs, readable):
    assert (load_workflow(json.dumps({"on": "push", "jobs": jobs})) is not None) is readable


# --- GitHub's record ---


@pytest.mark.parametrize("written, record, expected", [
    ("Ubuntu ${{ m.v }} ${{ m.s }}", "Ubuntu 3.15", True),
    ("a", "a", True),
    ("a", "ab", False),
    ("${{ x }}", "", True),
    ("a ${{ x }} b", "a b", True),
    ("a ${{ x }} b", "a 1 c", False),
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


def test_a_job_of_the_wrong_form():
    assert job_fits("a", None, "b") is False
    assert job_fits("a", None, "a") is True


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


def test_very_many_comparisons_are_no_answer():
    """Such a file is asked about again for every recorded job, so one answer must cost little."""
    record = recorded("Set up job", *[f"Test {i}" for i in range(900)])
    steps = [{"name": "Test ${{ x }}" + "${{ x }}" * i} for i in range(900)]
    assert recorded_steps(flow(steps), "o/r", "scan", record) is None
    assert recorded_steps(flow(steps[:30]), "o/r", "scan", record[:31]) == ("scan", record[1:31])


# --- OSV-Scanner's reusable workflow ---

REUSABLE = "google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml@v2"


@pytest.mark.parametrize("job, expected", [
    ({"uses": REUSABLE}, Use("OSV-Scanner", DEPENDENCIES, True)),
    ({"uses": REUSABLE.replace(".yml", "-pr.yml")}, Use("OSV-Scanner", DEPENDENCIES, True)),
    ({"uses": REUSABLE, "with": {"scan-args": "-r\n./"}}, Use("OSV-Scanner", DEPENDENCIES, True)),
    ({"uses": REUSABLE, "with": {"ref": "x"}}, Use("OSV-Scanner", DEPENDENCIES, True, True)),
    ({"uses": REUSABLE, "with": {"download-artifact": "x"}}, Use("OSV-Scanner", DEPENDENCIES, True, True)),
    ({"uses": REUSABLE, "with": {"scan-args": "image\nx"}}, Use("OSV-Scanner", DEPENDENCIES, True, True)),
    ({"uses": REUSABLE, "continue-on-error": "true"}, Use("OSV-Scanner", DEPENDENCIES, False)),
    ({"uses": REUSABLE, "with": {"scan-args": "--help"}}, None),
    ({"uses": REUSABLE, "with": {"scan-args": "${{ x && '--help' }}"}}, Use("OSV-Scanner", DEPENDENCIES, False)),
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
