import pytest
from growth import read_fast

from evgraph.adapters._security_tools import (
    CODE,
    DEPENDENCIES,
    TESTING,
    Use,
    may_name_tool,
    tools_in_action,
    tools_in_script,
)


def uses(text, strict=True):
    return [(use.tool, use.clear) for use in tools_in_script(text, strict)]


@pytest.mark.parametrize("text, tool, kind", [
    ("semgrep scan --config auto", "Semgrep", CODE),
    ("bandit -r src", "Bandit", CODE),
    ("gosec ./...", "gosec", CODE),
    ("snyk code test", "Snyk Code", CODE),
    ("govulncheck ./...", "govulncheck", DEPENDENCIES),
    ("go run golang.org/x/vuln/cmd/govulncheck@latest ./...", "govulncheck", DEPENDENCIES),
    ("osv-scanner scan -r .", "OSV-Scanner", DEPENDENCIES),
    ("pip-audit", "pip-audit", DEPENDENCIES),
    ("npm audit", "npm audit", DEPENDENCIES),
    ("trivy fs .", "Trivy", DEPENDENCIES),
    ("grype dir:.", "Grype", DEPENDENCIES),
    ("trivy repo .", "Trivy", DEPENDENCIES),
    ("snyk test", "Snyk", DEPENDENCIES),
    ("go test -fuzz=FuzzX ./x", "Go fuzzing", TESTING),
    ("cargo +nightly fuzz run a", "cargo-fuzz", TESTING),
])
def test_commands_that_start_a_tool(text, tool, kind):
    assert tools_in_script(text, True) == [Use(tool, kind, True)]
    assert may_name_tool(text)


def elsewhere(text):
    [use] = tools_in_script(text, True)
    return use.other_code


@pytest.mark.parametrize("text", [
    "trivy image nginx:latest",
    "trivy image --input app.tar",
    "trivy repo https://github.com/o/r",
    "trivy repo --output ./a.json github.com/o/r",
    "trivy repo .  https://github.com/o/r",
    "grype nginx:latest",
    "grype registry:ghcr.io/o/r:1 -o json",
    "grype --file ./out.json nginx",
    "grype nginx > ./out.json",
    "grype sbom:./bom.json",  # can be that of an image
    "grype $IMAGE",
    "snyk test --docker nginx",
    "snyk test https://github.com/o/r",
    "snyk test lodash@4.17.1",
    "semgrep scan --remote https://github.com/o/r --config auto",
    "osv-scanner scan image nginx:latest",
    "osv-scanner scan --docker nginx",
    "osv-scanner scan -D nginx",
])
def test_a_scan_of_an_image_or_an_address(text):
    assert elsewhere(text)


@pytest.mark.parametrize("text", [
    "trivy fs .",
    "trivy fs image",
    "trivy repo --severity HIGH ./",
    "trivy repo $GITHUB_WORKSPACE",
    "grype .",
    "grype . -o json --file out.json",
    "grype -q .",
    "grype -o=json . --file out.json",
    "grype dir:. 2>&1",
    "grype dir:src > out.json",
    "grype --only-fixed file:./go.sum",
    "grype ./app",
    "snyk test",
    "snyk test src --org=o@x",
    "semgrep scan --config auto src",
    "osv-scanner scan -r ./image",
    "osv-scanner scan source -r .",
])
def test_a_scan_of_files_of_the_job(text):
    assert not elsewhere(text)


@pytest.mark.parametrize("text, tool", [
    ('v=$(grep x f)\ngo run "golang.org/x/vuln/cmd/govulncheck@$v" ./...', "govulncheck"),
    ("go run golang.org/x/vuln/cmd/govulncheck@latest -format sarif ./... > a.sarif", "govulncheck"),
    ("govulncheck -mode=binary ./app", "govulncheck"),
    ("sudo trivy fs .", "Trivy"),
    ("CI=1 npx snyk test", "Snyk"),
    ("uv run bandit -r src", "Bandit"),
    ("/usr/local/bin/bandit -r src", "Bandit"),
    ("bandit -r \\\n  src", "Bandit"),
    ("bandit -r src  # don't fail", "Bandit"),
    ("bandit -r src 2>&1", "Bandit"),
    ("bandit -r $(pwd)", "Bandit"),
    ("bandit -r ${{ inputs.path }}", "Bandit"),
    ("trivy fs --scanners vuln,secret .", "Trivy"),
    ("trivy image --scanners vulnerability x", "Trivy"),
    ("trivy fs --download-db-only=false .", "Trivy"),
    ("trivy fs --format cyclonedx --scanners vuln .", "Trivy"),
    ("trivy fs -f sarif .", "Trivy"),
    ("npm ci && npm audit", "npm audit"),
    ("npm ci &&\n  npm audit", "npm audit"),
    ("npm audit --audit-level high", "npm audit"),
    ("pip-audit --fix --dry-run", "pip-audit"),  # audits, and does not fix
    ("semgrep ci --no-suppress-errors", "Semgrep"),
    ("# more \\\nbandit -r src", "Bandit"),  # a comment does not go on in the next line
    ("# this || that ||\nbandit -r src", "Bandit"),
    ("npm ci &&\n\n  # and then\n  npm audit", "npm audit"),
    ("echo a \\\\\nbandit -r src\necho b", "Bandit"),  # two backslashes are one sign, and the line ends
    ("echo 'it # is' && bandit -r src", "Bandit"),
    ("bandit -r ${{ inputs.path || 'src' }}", "Bandit"),
    # Brackets that are closed in their line change nothing for the lines after it.
    ("v=$(grep x f | cut -d= -f2)\ngovulncheck ./...", "govulncheck"),
    ("v=`grep x f | cut -d= -f2`\ngovulncheck ./...", "govulncheck"),
    ("(cd web && npm ci)\nnpm audit", "npm audit"),
    ("(cd web || exit 1)\nnpm audit", "npm audit"),
    ("find . \\( -name a -o -name b \\) -print\nbandit -r src", "Bandit"),
    ("names=()\nbandit -r src", "Bandit"),
    ("echo 'a ( b' \"c ; d\" \\(\nbandit -r src", "Bandit"),
    ("bandit -r src --name 'a | b'", "Bandit"),
    ("${{ github.workspace }}/scripts/setup.sh\nbandit -r src", "Bandit"),
    ("names=(a b)\nbandit -r src", "Bandit"),
    ("shopt -s globstar\nbandit -r src", "Bandit"),
    ("set -euxo pipefail\nset -o nounset\nbandit -r src", "Bandit"),
    ("bandit -r ${{ matrix.path == 'a' && 'src' || 'lib' }}", "Bandit"),
])
def test_ways_to_write_a_command(text, tool):
    assert uses(text) == [(tool, True)]


@pytest.mark.parametrize("text", [
    "echo govulncheck ./...",
    "# govulncheck ./...",
    "make security",
    "go install golang.org/x/vuln/cmd/govulncheck@latest",
    "pip install pip-audit bandit",
    "python -m pip_audit",
    "npm run audit",
    "go test ./...",
    "go test -run Fuzz ./...",
    "cargo fuzz build",
    "trivy config .",
    "snyk monitor",
    "snyk iac test",
])
def test_other_commands(text):
    assert uses(text) == []


@pytest.mark.parametrize("text", [
    "govulncheck -version",
    "govulncheck -mode=extract ./app",
    "govulncheck -mode extract ./app",
    "gosec -h ./...",
    "gosec --help",
    "bandit --version",
    "bandit -version x",
    "bandit -help x",
    "pip-audit --version",
    "pip-audit -version",
    "pip-audit -help",
    "go run ./x a b",
    "go run golang.org/x/vuln/cmd/other@latest ./...",
    "trivy fs --format spdx3-json .",
    "trivy --version",
    "trivy fs --help",
    "trivy fs --scanners secret .",
    "trivy fs --scanners=misconfig,secret .",
    "trivy image --download-db-only",
    "trivy image --download-java-db-only",
    "trivy fs --generate-default-config .",
    "trivy fs --format cyclonedx --output bom.json .",  # writes a list of parts, and looks for nothing
    "trivy image -f spdx-json x",
    "trivy image --format=spdx x",
    "grype db update",
    "grype -c grype.yaml db update",
    "grype config",
    "grype completion bash",
    "grype explain --id CVE-2021-36159",
    "grype help",
    "grype version",
    "pip-audit --dry-run",
    "pip-audit -d -r requirements.txt",
    "pip-audit -V",
    "npm audit signatures",
    "npm audit --omit dev signatures",
    "npm audit fix",
    "osv-scanner fix -L package-lock.json",
    "semgrep --version",
    "semgrep scan --validate --config rules",
    "semgrep scan --test rules",
    "snyk test --help",
    "go test -c -fuzz=FuzzX ./x",
    "go test -fuzz=FuzzX -list . ./x",
    "go test -n -fuzz=FuzzX ./x",
    "semgrep scan --show-supported-languages",
    "semgrep scan --dump-command-for-core --config rules",
    "semgrep scan -d --config rules",
])
def test_options_with_which_a_tool_does_not_scan(text):
    assert uses(text) == []


@pytest.mark.parametrize("text, tool", [
    ("npm audit || true", "npm audit"),
    ("bandit -r $(pwd)|| true", "Bandit"),
    ("bandit -r a#b || true", "Bandit"),
    ("bandit --version ||\n  bandit -r src", "Bandit"),
    ("make x || # or else\n  bandit -r src", "Bandit"),
    ("pip-audit | tee log", "pip-audit"),
    ("bandit -r src; true", "Bandit"),
    ("bandit -r src &", "Bandit"),
    ("npm ci && npm audit\necho done", "npm audit"),
    ("if x; then\n  bandit -r src\nfi", "Bandit"),
    ("set +e\nbandit -r src\necho x", "Bandit"),
    ("set -x +e\nbandit -r src\necho x", "Bandit"),
    ("exit 0\nbandit -r src", "Bandit"),
    ('[ -z "$X" ] && exit 0\nbandit -r src', "Bandit"),
    ("trap 'exit 0' ERR\nbandit -r src", "Bandit"),
    ("cat <<E\nbandit -r src\nE", "Bandit"),
    ("f() {\nbandit -r src\n}", "Bandit"),
    ("[ -f x ] || {\nbandit -r src\n}", "Bandit"),
    ("echo $(\nbandit -r src\n)", "Bandit"),
    ("echo `\nbandit -r src\n`", "Bandit"),
    ('echo "a\nbandit -r src\n"', "Bandit"),  # inside a text
    ("npm audit ${{ matrix.soft && '|| true' || '' }}", "npm audit"),
    ("npm audit ${{ matrix.soft && '; true' || '' }}", "npm audit"),
    ("npm audit ${{ matrix.soft && '\n true' || '' }}", "npm audit"),
    ("bandit -r src ${{ inputs.x && '--help' || '' }}", "Bandit"),
    ("trivy fs . ${{ inputs.x && '--download-db-only' }}", "Trivy"),
    ("${{ inputs.x && 'exit 0;' }}\nbandit -r src", "Bandit"),
    ("echo $(true && bandit -r src)", "Bandit"),
    ("echo `true && bandit -r src`", "Bandit"),
    ("(cd x && bandit -r src)", "Bandit"),
    ("bandit -r src \\\n  || true", "Bandit"),
    ("bandit -r src\\\n#x || true", "Bandit"),  # the sign belongs to the word src#x
    ("bandit -r src  \\\\ || true", "Bandit"),
    ("X=1 exit 0\nbandit -r src", "Bandit"),
    ("command exit 0\nbandit -r src", "Bandit"),
    ("builtin set +e\nbandit -r src\necho x", "Bandit"),
    ("shopt -u x\nbandit -r src", "Bandit"),
    ("shopt -uo errexit\nbandit -r src\necho x", "Bandit"),
    ("${{ inputs.soft && 'set +e' || '' }}\nbandit -r src\necho x", "Bandit"),
    ("cd x && ${{ inputs.command }}\nbandit -r src", "Bandit"),
    ("${{ inputs.a }}${{ inputs.b }}\nbandit -r src", "Bandit"),
    ("${{ inputs.a }}exit 0\nbandit -r src", "Bandit"),
    ("${{ inputs.a }}set +e\nbandit -r src\necho x", "Bandit"),
    ("${{ inputs.a }}${{ inputs.b }}exit 0\nbandit -r src", "Bandit"),
    ("ex${{ inputs.a }}it 0\nbandit -r src", "Bandit"),
    ("exit${{ inputs.a }} 0\nbandit -r src", "Bandit"),
    ("X=1 ${{ inputs.a }}exit 0\nbandit -r src", "Bandit"),
    ("set ${{ inputs.a }}\nbandit -r src\necho x", "Bandit"),
    ('echo "("; set +e; echo ")"\nbandit -r src\necho x', "Bandit"),
    ("echo '('; exit 0; echo ')'\nbandit -r src", "Bandit"),
    ("echo \\(; exit 0; echo \\)\nbandit -r src", "Bandit"),
    ("v=$(true; bandit -r src)", "Bandit"),
    ("(true\nbandit -r src)", "Bandit"),
    ("alias bandit=true\nbandit -r src", "Bandit"),
    ("kill $$\nbandit -r src", "Bandit"),
    ("goto end\nbandit -r src", "Bandit"),
    ("@GOTO end\nbandit -r src", "Bandit"),
    ("EXIT /b 0\nbandit -r src", "Bandit"),
    ("<#\nbandit -r src\n#>", "Bandit"),
    ("semgrep ci", "Semgrep"),  # ends well after an error of its own
    ("set -n\nbandit -r src", "Bandit"),  # the shell then runs nothing
    ("set -en\nbandit -r src", "Bandit"),
    ("set -e -o noexec\nbandit -r src", "Bandit"),
    *((f"{word} x\nbandit -r src", "Bandit") for word in (
        ".", "alias", "case", "do", "elif", "else", "eval", "exec", "exit", "for", "function", "goto", "if", "kill",
        "return", "select", "source", "then", "trap", "until", "while")),
])
def test_a_start_or_a_result_that_may_be_hidden(text, tool):
    assert uses(text) == [(tool, False)]


@pytest.mark.parametrize("function", ["bandit() ( true )", "bandit ( ) ( true )", "bandit() { true; }"])
def test_a_function_with_the_name_of_a_tool(function):
    assert not any(clear for _, clear in uses(f"{function}\nbandit -r src"))


def test_only_the_last_line_counts_without_a_strict_shell():
    assert uses("bandit -r a\necho x", strict=False) == [("Bandit", False)]
    assert uses("echo x\nbandit -r a\n# end\n", strict=False) == [("Bandit", True)]


def test_a_very_long_line_is_not_read():
    assert uses("echo " + "x" * 50_000 + "\nbandit -r src") == [("Bandit", False)]


def action(name, **inputs):
    step = {"uses": f"{name}@v1", "with": {key.replace("_", "-"): value for key, value in inputs.items()}}
    return [(use.tool, use.clear) for use in tools_in_action(step)]


@pytest.mark.parametrize("name, tool", [
    ("github/codeql-action/analyze", "CodeQL"),
    ("PyCQA/bandit-action", "Bandit"),
    ("golang/govulncheck-action", "govulncheck"),
    ("google/osv-scanner-action/osv-scanner-action", "OSV-Scanner"),
    ("pypa/gh-action-pip-audit", "pip-audit"),
    ("aquasecurity/trivy-action", "Trivy"),
    ("anchore/scan-action", "Grype"),
    ("snyk/actions/node", "Snyk"),
    ("snyk/actions/python", "Snyk"),
    ("snyk/actions/docker", "Snyk"),
    ("google/clusterfuzzlite/actions/run_fuzzers", "ClusterFuzzLite"),
    ("google/oss-fuzz/infra/cifuzz/actions/run_fuzzers", "CIFuzz"),
])
def test_actions_without_inputs(name, tool):
    assert action(name) == [(tool, True)]
    assert may_name_tool(name)


@pytest.mark.parametrize("name", ["zaproxy/action-baseline", "zaproxy/action-full-scan", "zaproxy/action-api-scan"])
def test_zap_shows_its_errors_only_with_one_setting(name):
    assert may_name_tool(name)
    assert action(name) == [("ZAP", False)]
    for value, clear in (("true", True), ("True", True), ("false", False), ("", False), ("${{ inputs.x }}", False)):
        [use] = tools_in_action({"uses": f"{name}@v1", "with": {"fail_action": value}})
        assert (use.tool, use.clear) == ("ZAP", clear)


@pytest.mark.parametrize("name, inputs, other", [
    *((f"zaproxy/action-{kind}", {"target": "https://example.com"}, True)
      for kind in ("baseline", "full-scan", "api-scan")),
    ("aquasecurity/trivy-action", {}, True),  # an image by default
    ("aquasecurity/trivy-action", {"image-ref": "nginx"}, True),
    ("aquasecurity/trivy-action", {"scan-type": "image", "input": "x.tar"}, True),
    ("aquasecurity/trivy-action", {"scan-type": "fs", "image-ref": "nginx"}, True),  # comes before scan-ref
    ("aquasecurity/trivy-action", {"scan-type": "fs", "input": "x.tar"}, True),
    ("aquasecurity/trivy-action", {"scan-type": "repo", "scan-ref": "https://github.com/o/r"}, True),
    ("aquasecurity/trivy-action", {"scan-type": "repo", "scan-ref": "."}, False),
    ("aquasecurity/trivy-action", {"scan-type": "repo"}, False),
    ("aquasecurity/trivy-action", {"scan-type": "fs", "scan-ref": "src"}, False),
    ("aquasecurity/trivy-action", {"scan-type": "rootfs", "scan-ref": "x"}, False),
    ("anchore/scan-action", {"path": "."}, False),
    ("anchore/scan-action", {"image": "nginx"}, True),
    ("anchore/scan-action", {"path": ".", "image": "nginx"}, True),
    ("anchore/scan-action", {"sbom": "bom.json"}, True),
    ("anchore/scan-action", {"path": ".", "sbom": "bom.json"}, True),
    ("anchore/scan-action", {}, True),
    ("snyk/actions/docker", {"image": "nginx"}, True),
    ("snyk/actions/node", {}, False),
    ("snyk/actions/node", {"args": "--docker nginx"}, True),
    ("google/osv-scanner-action/osv-scanner-action", {"scan-args": "scan image nginx"}, True),
    ("google/osv-scanner-action/osv-scanner-action", {"scan-args": "image\nnginx"}, True),
    ("google/osv-scanner-action/osv-scanner-action", {"scan-args": "--docker=nginx"}, True),
    ("google/osv-scanner-action/osv-scanner-action", {"scan-args": "-r\n./"}, False),
])
def test_what_an_action_looks_at(name, inputs, other):
    [use] = tools_in_action({"uses": f"{name}@v1", "with": inputs})
    assert use.other_code is other


FUZZERS = [
    ("google/clusterfuzzlite/actions/run_fuzzers", "ClusterFuzzLite"),
    ("google/oss-fuzz/infra/cifuzz/actions/run_fuzzers", "CIFuzz"),
]


@pytest.mark.parametrize("name, tool", FUZZERS)
@pytest.mark.parametrize("mode, clear", [
    ("code-change", True),
    ("batch", True),
    ("${{ matrix.mode }}", False),
    ("prune", None),
    ("coverage", None),
])
def test_modes_of_the_fuzzers(name, tool, mode, clear):
    assert action(name, mode=mode) == ([] if clear is None else [(tool, clear)])


@pytest.mark.parametrize("name, tool", FUZZERS)
def test_a_dry_run_of_the_fuzzers_hides_errors(name, tool):
    assert action(name, dry_run="true") == [(tool, False)]
    assert action(name, dry_run="false") == [(tool, True)]


@pytest.mark.parametrize("name, inputs, expected", [
    ("github/codeql-action/analyze", {"skip_queries": "true"}, [("CodeQL", False)]),
    ("github/codeql-action/analyze", {"skip_queries": "false"}, [("CodeQL", True)]),
    ("github/codeql-action/upload-sarif", {}, []),
    ("github/codeql-action/init", {}, []),
    ("semgrep/semgrep-action", {}, [("Semgrep", False)]),  # runs semgrep ci
    ("securego/gosec", {}, []),  # its default is to print the help
    ("securego/gosec", {"args": "./..."}, [("gosec", True)]),
    ("securego/gosec", {"args": "-no-fail -fmt sarif ./..."}, [("gosec", True)]),
    ("pypa/gh-action-pip-audit", {"internal_be_careful_allow_failure": "true"}, [("pip-audit", False)]),
    ("pypa/gh-action-pip-audit", {"internal_be_careful_extra_flags": "--dry-run"}, []),
    ("pypa/gh-action-pip-audit", {"internal_be_careful_extra_flags": "${{ inputs.x && '--help' }}"},
     [("pip-audit", False)]),
    ("anchore/scan-action", {"path": ".", "fail_build": "true"}, [("Grype", True)]),
    ("anchore/scan-action", {"path": ".", "fail_build": "True"}, [("Grype", True)]),
    ("anchore/scan-action", {"path": ".", "fail_build": ""}, [("Grype", True)]),  # the default is true
    ("anchore/scan-action", {"path": ".", "fail_build": "false"}, [("Grype", False)]),  # hides also a crash
    ("anchore/scan-action", {"path": ".", "fail_build": "no"}, [("Grype", False)]),
    ("anchore/scan-action", {"path": ".", "fail_build": "${{ inputs.x }}"}, [("Grype", False)]),
    ("google/osv-scanner-action/osv-scanner-action", {"scan_args": "--recursive\n./"}, [("OSV-Scanner", True)]),
    ("google/osv-scanner-action/osv-scanner-action", {"scan_args": "fix\n-L\nx"}, []),
    ("google/osv-scanner-action/osv-scanner-action", {"scan_args": "--help"}, []),
    (
        "google/osv-scanner-action/osv-scanner-action",
        {"scan_args": "-r ./ ${{ inputs.x && '--help' }}"},
        [("OSV-Scanner", False)],
    ),
    ("google/osv-scanner-action/osv-scanner-action", {"scan_args": "-r ${{ inputs.x }}"}, [("OSV-Scanner", True)]),
    ("google/osv-scanner-action/osv-reporter-action", {}, []),
    ("aquasecurity/trivy-action", {"scan_type": "config"}, []),
    ("aquasecurity/trivy-action", {"Scan_Type": "config"}, []),  # GitHub ignores the case
    ("aquasecurity/trivy-action", {"scan_type": "fs"}, [("Trivy", True)]),
    ("aquasecurity/trivy-action", {"scanners": "secret"}, []),
    ("aquasecurity/trivy-action", {"scanners": "vuln,secret"}, [("Trivy", True)]),
    ("aquasecurity/trivy-action", {"scanners": "${{ inputs.x }}"}, [("Trivy", False)]),
    ("aquasecurity/trivy-action", {"scan_type": "${{ matrix.x }}"}, [("Trivy", False)]),
    ("aquasecurity/trivy-action", {"format": "sarif"}, [("Trivy", True)]),
    ("aquasecurity/trivy-action", {"format": "cyclonedx"}, []),
    ("aquasecurity/trivy-action", {"format": "cyclonedx", "scanners": "vuln"}, [("Trivy", True)]),
    ("aquasecurity/trivy-action", {"format": "${{ matrix.x }}"}, [("Trivy", False)]),
    ("aquasecurity/setup-trivy", {}, []),
    ("securego/gosec", {"args": "./... ${{ inputs.x && '--help' }}"}, [("gosec", False)]),
    ("snyk/actions/node", {"args": "${{ inputs.x && '--help' }}"}, [("Snyk", False)]),
    ("snyk/actions/setup", {}, []),
    ("snyk/actions/iac", {}, []),
    ("snyk/actions/node", {"command": "monitor"}, []),
    ("snyk/actions/node", {"command": "test ${{ inputs.x && '|| true' }}"}, [("Snyk", False)]),
    ("snyk/actions/node", {"command": "code test"}, [("Snyk Code", True)]),
    ("snyk/actions/node", {"command": "test", "args": "--severity-threshold=high"}, [("Snyk", True)]),
    ("anchore/scan-action/download-grype", {}, []),
    ("google/clusterfuzzlite/actions/build_fuzzers", {}, []),
    ("actions/checkout", {}, []),
])
def test_inputs_of_actions(name, inputs, expected):
    assert action(name, **inputs) == expected


@pytest.mark.parametrize("step", [
    {},
    {"uses": None},
    {"uses": ["securego/gosec@v2"]},
    {"uses": "aquasecurity/trivy-action@v1", "with": "text"},
    {"uses": "snyk/actions/node@v1", "with": {"command": ["monitor"], None: "x"}},
])
def test_a_step_of_the_wrong_form_raises_nothing(step):
    tools_in_action(step)


def test_a_file_without_the_name_of_a_tool():
    assert not may_name_tool("on: push\njobs: {a: {steps: [{run: make test}]}}")


@pytest.mark.parametrize("piece", [
    "${{", "a ", "a", "a;", ")", "(", "&", "| ", "bandit\\\n", "bandit x\n", "sudo ", "A=1 ", "uv run ", "'", '"" ',
    "x && ", "set +a ", "npm audit;", "trivy fs --scanners a;", "\n", "#", "$(", "`",
    "\\", " \\\n", "&&\n", "#\\\n", "'a' ", "${{ '", "${{ '|' }}", "@", "command ",
])
@pytest.mark.parametrize("start", ["", "grype "])
def test_hostile_scripts_are_read_fast(start, piece):
    read_fast(lambda size: tools_in_script(start + piece * (size // len(piece)), True))


def test_hostile_inputs_are_read_fast():
    read_fast(lambda size: action("securego/gosec", args="-x " * (size // 3)))
    read_fast(lambda size: action("aquasecurity/trivy-action", scanners="a," * (size // 2)))
