"""Recognizes known security tools in the commands and actions of a workflow step. Pure functions.

A tool is on the list if its main job is finding security problems and it has a fixed action or command. The kind
belongs to the command, not to the brand.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, replace

LIST_VERSION = "2026-12-26"
CODE = "code-analysis"
DEPENDENCIES = "dependency-scanning"
TESTING = "security-testing"

# An expression of GitHub, such as ${{ github.sha }}. It stops at the next opening, so that a text full of
# openings is read once and not again from every one of them.
EXPRESSION = re.compile(r"\$\{\{(?:(?!\$\{\{|\}\}).)*\}\}", re.DOTALL)

# A file without any of these words names no tool of the list, so it need not be parsed.
_WORDS = re.compile(
    r"codeql|semgrep|bandit|gosec|snyk|govulncheck|osv-scanner|audit|trivy|grype|anchore|fuzz|zaproxy", re.IGNORECASE
)

# In an expression, a quoted text that can end the command, or that can keep a tool from scanning:
# ${{ matrix.soft && '|| true' || '' }}. What an expression takes from elsewhere, as ${{ inputs.arguments }}
# does, is not known. It is taken for an ordinary argument.
_QUOTED = re.compile(r"'[^']*'")
_CHANGES_A_COMMAND = re.compile(
    r"[|;&<>()`\n\r]|\b(?:exit|fix|signatures|cyclonedx|spdx)\b"
    r"|(?<![\w-])--?(?:h|help|v|version|d|dry-run|c|n|list|mode|test|validate|scanners|show-supported-languages"
    r"|download-(?:java-)?db-only|generate-default-config)\b",
    re.IGNORECASE,
)
_PLAIN = "EXPRESSION"
_UNKNOWN = "UNKNOWN-EXPRESSION"

# A longer line of a script is not read: the time to split it grows with the square of the length of a word.
_LINE_LENGTH = 20_000


@dataclass(frozen=True)
class Use:
    """A step of a file that names a tool."""

    tool: str
    kind: str
    clear: bool  # False: the start or the result of the tool may be hidden
    # It may not look at the released code: the job checks out something else, or nothing before this step, or the
    # tool looks at an image or an address, which can come from anywhere.
    other_code: bool = False
    fetches: bool = False  # the action checks out the code itself


def text_of(value: object) -> str:
    """Only a text. A list or mapping can be built from aliases, and be endless when written out."""
    return value if isinstance(value, str) else ""


def table_of(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def inputs_of(step: dict) -> dict[str, object]:
    """What a step passes to its action. GitHub ignores the case of the names."""
    return {name.lower(): value for name, value in table_of(step.get("with")).items() if isinstance(name, str)}


def is_on(value: object) -> bool:
    """Whether a setting that is off by default is on, or may be on."""
    return value is not None and text_of(value).strip().lower() != "false"


def may_name_tool(text: str) -> bool:
    """False if the text of a file names no tool of the list."""
    return _WORDS.search(text) is not None


def without_expressions(text: str) -> str:
    """The text with one word in place of each expression: _UNKNOWN for one that can change a command."""

    def word(expression: re.Match) -> str:
        texts = _QUOTED.findall(expression[0])
        return _UNKNOWN if any(_CHANGES_A_COMMAND.search(text) for text in texts) else _PLAIN

    return EXPRESSION.sub(word, text)


# --- commands ---

_RUNNERS = (
    ["sudo"],
    ["time"],
    ["env"],
    ["uv", "run"],
    ["uvx"],
    ["pipx", "run"],
    ["poetry", "run"],
    ["python", "-m"],
    ["python3", "-m"],
    ["npx"],
)
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
_INFORMATION = frozenset({"--help", "-h", "-help", "--version", "-version"})
_GRYPE_COMMANDS = frozenset({"db", "config", "completion", "explain", "help"})
_SEMGREP_WITHOUT_SCAN = ("--validate", "--test", "--show-supported-languages", "--dump-command-for-core", "-d")
# Trivy writes a list of parts in these formats, and scans only if --scanners is given.
_TRIVY_LISTS = frozenset({"cyclonedx", "spdx", "spdx-json", "spdx3-json"})


def _values(words: list[str], *names: str) -> list[str]:
    """What the options with these names are set to: --name value and --name=value."""
    found = []
    for i, word in enumerate(words):
        option, sign, value = word.partition("=")
        if option in names:
            found.append(value if sign else "".join(words[i + 1 : i + 2]))
    return found


def _has(words: list[str], *names: str) -> bool:
    """Whether one of these options without a value is given: --name, but not --name=false."""
    for word in words:
        option, _, value = word.partition("=")
        if option in names and value.lower() != "false":
            return True
    return False


# A word for a file or folder of the job. Any other one can also be the name of an image or a repository.
_LOCAL = re.compile(r"(?:dir|file):|\.{1,2}(?:/|$)|/|\$\{?(?:GITHUB_WORKSPACE|PWD)\b")
_ADDRESS = re.compile(r"://|@|^[\w-]+(?:\.[\w-]+)+/")  # of a repository or a package


def _targets(words: list[str]) -> list[str]:
    """What a tool may be pointed at with these words. One after an option can be its value, and is left out."""
    end = next((at for at, word in enumerate(words) if _SIGNS.issuperset(word)), len(words))  # "> file" or "2>&1"
    found, others = [], []
    before = ""
    for word in words[: end - 1 if words[end - 1 : end] in (["1"], ["2"]) else end]:
        if not word.startswith("-"):
            (others if before.startswith("-") and "=" not in before else found).append(word)
        before = word
    return found or others


def _is_local(targets: list[str]) -> bool:
    return bool(targets) and all(_LOCAL.match(word) for word in targets)


def _trivy_scans(scanners: list[str], formats: list[str]) -> bool:
    """Whether Trivy looks for vulnerabilities. It does so by default, but not for a list of parts."""
    if scanners:
        return any(name.strip() in ("vuln", "vulnerability") for text in scanners for name in text.split(","))
    return not _TRIVY_LISTS & set(formats)


def _command(words: list[str]) -> Use | None:
    """The tool of the list that these words start, unless it runs no scan with these options."""
    at = 0
    again = True
    while again:
        again = False
        if at < len(words) and _ASSIGNMENT.match(words[at]):
            at += 1
            again = True
        for runner in _RUNNERS:
            if words[at : at + len(runner)] == runner:
                at += len(runner)
                again = True
    if at >= len(words):
        return None
    options = words[at + 1 :]
    plain = [word for word in options if not word.startswith("-")]
    first = plain[0] if plain else ""
    if first == "version" or not _INFORMATION.isdisjoint(options):
        return None
    match words[at].rsplit("/", 1)[-1]:
        case "semgrep":  # https://github.com/semgrep/semgrep
            if first in ("ci", "scan") and not _has(options, *_SEMGREP_WITHOUT_SCAN):
                # By default, "semgrep ci" ends without a failure after an error of its own.
                clear = first == "scan" or "--no-suppress-errors" in options
                return Use("Semgrep", CODE, clear, _has(options, "--remote"))
        case "bandit":  # https://github.com/PyCQA/bandit/blob/main/doc/source/start.rst
            if first:
                return Use("Bandit", CODE, True)
        case "gosec":  # https://github.com/securego/gosec
            if first:
                return Use("gosec", CODE, True)
        case "snyk":
            if plain[:2] == ["code", "test"]:
                # https://github.com/snyk/cli/blob/main/help/cli-commands/code-test.md
                return Use("Snyk Code", CODE, True)
            if first == "test":  # https://github.com/snyk/cli/blob/main/help/cli-commands/test.md
                targets = _targets(options[options.index(first) + 1 :])
                elsewhere = _has(options, "--docker") or any(map(_ADDRESS.search, targets))
                return Use("Snyk", DEPENDENCIES, True, elsewhere)
        case "govulncheck":  # https://github.com/golang/vuln
            if first and _govulncheck_scans(options):
                return Use("govulncheck", DEPENDENCIES, True)
        case "go":
            if first == "run" and len(plain) > 2 and plain[1].split("@")[0] == "golang.org/x/vuln/cmd/govulncheck":
                if _govulncheck_scans(options):
                    return Use("govulncheck", DEPENDENCIES, True)
            # https://github.com/golang/go/blob/master/src/cmd/go/internal/test/test.go
            # With -c, -list or -n it runs no test.
            fuzzes = any(_values(options, "-fuzz", "--fuzz"))
            if first == "test" and fuzzes and not _has(options, "-c", "--c", "-list", "--list", "-n", "--n"):
                return Use("Go fuzzing", TESTING, True)
        case "osv-scanner":  # https://github.com/google/osv-scanner
            if first == "scan":
                return Use("OSV-Scanner", DEPENDENCIES, True, _osv_scans_image(options))
        case "pip-audit":  # https://github.com/pypa/pip-audit
            # A dry run only collects the dependencies. With --fix it audits them, and fixes nothing.
            if not _has(options, "-V") and (not _has(options, "-d", "--dry-run") or _has(options, "--fix")):
                return Use("pip-audit", DEPENDENCIES, True)
        case "npm":  # https://github.com/npm/cli/blob/latest/docs/lib/content/commands/npm-audit.md
            if first == "audit" and not {"signatures", "fix"} & set(plain):
                return Use("npm audit", DEPENDENCIES, True)
        case "trivy":  # https://github.com/aquasecurity/trivy
            no_scan = _has(options, "--download-db-only", "--download-java-db-only", "--generate-default-config", "-v")
            if first in ("fs", "repo", "image") and not no_scan:
                scanners = _values(options, "--scanners", "--security-checks")
                if _trivy_scans(scanners, _values(options, "--format", "-f")):
                    targets = _targets(options[options.index(first) + 1 :])
                    elsewhere = first == "image" or (first == "repo" and not _is_local(targets))
                    return Use("Trivy", DEPENDENCIES, True, elsewhere)
        case "grype":  # https://github.com/anchore/grype
            if first and not _GRYPE_COMMANDS & set(plain):
                return Use("Grype", DEPENDENCIES, True, not _is_local(_targets(options)))
        case "cargo":  # https://github.com/rust-fuzz/cargo-fuzz
            if [word for word in plain if not word.startswith("+")][:2] == ["fuzz", "run"]:
                return Use("cargo-fuzz", TESTING, True)
    return None


def _osv_scans_image(words: list[str]) -> bool:
    plain = [word for word in words if not word.startswith("-")]
    return "image" in (plain[:1] if plain[:1] != ["scan"] else plain[1:2]) or _has(words, "--docker", "-D")


def _govulncheck_scans(options: list[str]) -> bool:
    """Its other modes extract or convert data."""
    return all(mode in ("source", "binary") for mode in _values(options, "-mode", "--mode"))


# --- scripts ---

# After one of these, a line need not run, or a failure need not stop the script.
_CONTROL = frozenset(
    {
        ".", "alias", "case", "do", "elif", "else", "eval", "exec", "exit", "for", "function", "goto", "if", "kill",
        "return", "select", "source", "then", "trap", "until", "while",
    }
)  # fmt: skip
_BEFORE_CONTROL = frozenset({"command", "builtin", "!"})
# With "set": an option that is switched off or not known, or the one with which the shell runs nothing (-n).
_SET = re.compile(rf"\+|.*{_PLAIN}|-[a-z]*n|noexec$")
_EXPRESSION_AND_PATH = re.compile(rf"(?:{_PLAIN})+/")
_SIGNS = frozenset("();<>|&")
# What the lexer treats in a special way. Without it, a line is only words with spaces in between.
_FOR_LEXER = re.compile(r"""[\\'"();<>|&]|[^\S \t]""")
_QUOTED_OR_ESCAPED = re.compile(r"""\\.|'[^']*'|"(?:[^"\\]|\\.)*\"""")
_REDIRECTION = re.compile(r">&|<&|&>|>\|")
# A line up to its comment. Only a "#" at the start of a word starts one. It stops early at an open quote.
_CODE = re.compile(
    r"""(?:[^\\'"#]+|\\.|'[^']*'|"(?:[^"\\]|\\.)*"|(?<=[^\s;&|()<>])#|\\$)*"""
)


def _without_comment(line: str, inside_word: bool) -> str:
    """`inside_word`: the line before ends in a word that goes on here."""
    start = "x" if inside_word else ""
    end = _CODE.match(start + line).end() - len(start)
    return line[:end] if line[end : end + 1] == "#" else line


def script_lines(text: str) -> list[str]:
    """The lines of a script without comments. One that goes on in the next line is joined with it."""
    lines = []
    parts: list[str] = []
    ends_in_word = False  # a backslash at the end of the line before, without a space
    ends_in_sign = False  # && or | at the end of the line before
    for line in text.split("\n"):
        code = _without_comment(line.rstrip("\r"), ends_in_word)
        ends_in_word = False
        if "<#" in line:  # the start of a comment of PowerShell, which can hold many lines
            parts.append(f"{_UNKNOWN} ")
        if (len(code) - len(code.rstrip("\\"))) % 2 == 1:
            code = code[:-1]
            parts.append(code)
            ends_in_word = bool(code) and not code[-1].isspace()
            ends_in_sign = False
            continue
        if ends_in_sign and not code.strip():
            continue  # an empty line or a comment in between
        parts.append(code)
        ends_in_sign = code.rstrip().endswith(("&&", "|"))
        if ends_in_sign:
            parts.append(" ")
            continue
        lines.append("".join(parts).strip())
        parts = []
    lines.append("".join(parts).strip())
    return [line for line in lines if line]


@dataclass
class _Line:
    """A line of a script, split where one command ends and the next one starts."""

    parts: list[list[str]]
    clear: bool  # False: a command in this line may not run, or its failure may not be seen
    hides: bool  # the same for this line and all lines after it
    joined: bool  # "a && b": the line fails if one of its commands fails


def _may_be_control(word: str) -> bool:
    """Whether an expression can make the word a command that changes how the script goes on.

    It can be anything, also nothing. With a "/" right after it, or before it, the word is a path.
    """
    before, expression, _ = word.partition(_PLAIN)
    if not expression or _EXPRESSION_AND_PATH.match(word, len(before)):
        return False
    return any(command.startswith(before.lower()) for command in (*_CONTROL, *_BEFORE_CONTROL, "set", "shopt"))


def _is_control(part: list[str]) -> bool:
    for i, word in enumerate(part):
        word = word.lstrip("@")  # it only hides the command from the log
        if _may_be_control(word):
            return True
        word = word.lower()  # Windows ignores the case
        if word in _BEFORE_CONTROL or _ASSIGNMENT.match(word):
            continue
        if word == "set":
            return any(map(_SET.match, part[i:]))
        if word == "shopt":
            return any(re.match(r"-\w*[uo]", option) for option in part[i:])
        return word in _CONTROL
    return False


def _lexer(line: str) -> shlex.shlex:
    # Quoted and escaped signs are ordinary characters, but the lexer does not tell them apart.
    plain = _QUOTED_OR_ESCAPED.sub(lambda text: re.sub(r"[();<>|&]", "_", text[0]), line)
    lexer = shlex.shlex(plain, posix=True, punctuation_chars=True)
    lexer.commenters = ""
    lexer.whitespace_split = True
    return lexer


def _split(line: str) -> _Line | None:
    """None if the line cannot be split, for example in the middle of a text over several lines."""
    if len(line) > _LINE_LENGTH:
        return None
    words = _lexer(line) if _FOR_LEXER.search(line) else line.split()
    parts: list[list[str]] = [[]]
    outside = [True]  # for each part: whether it stands in no bracket, so that "exit" ends the script
    signs = set()
    clear = "`" not in line
    hides = _UNKNOWN in line or line.count("`") % 2 == 1
    opened = 0
    try:
        for word in words:
            if not word or not _SIGNS.issuperset(word):
                parts[-1].append(word)
                hides = hides or word == "{"
                continue
            before = parts[-1][-1] if parts[-1] else ""
            # "name ()" starts a function, but names=() is an empty list.
            if "()" in before + word and not before.endswith(("$", "=")):
                hides = True
            hides = hides or "<<" in word
            word = _REDIRECTION.sub("", word)
            for sign in word:
                opened += (sign == "(") - (sign == ")")
                hides = hides or opened < 0
                clear = clear and not (opened > 0 and sign in ";&|")
            between = re.findall(r"[;&|]+", word)
            if between:
                signs.update(between)
                parts.append([])
                outside.append(opened == 0)
            else:
                parts[-1].append(word)
    except ValueError:  # an open quote
        return None
    goes_on = not parts[-1] and not signs <= {";", "&"}
    control = any(_is_control(part) for part, matters in zip(parts, outside) if matters)
    clear = (clear or not signs) and signs <= {"&&"}
    return _Line(parts, clear, hides or opened != 0 or goes_on or control, bool(signs))


def tools_in_script(text: str, strict: bool) -> list[Use]:
    """The tools that the commands of a script clearly start. `strict`: the shell stops at the first failure."""
    lines = script_lines(without_expressions(text))
    found = []
    hidden = False
    for number, line in enumerate(lines, 1):
        read = _split(line)
        if read is None:
            hidden = True
            continue
        hidden = hidden or read.hides
        last = number == len(lines)
        # The result of the script is that of its last line. A strict shell goes on after a failure in "a && b".
        clear = read.clear and not hidden and (last or (strict and not read.joined))
        for part in read.parts:
            use = _command(part)
            if use is not None:
                found.append(replace(use, clear=use.clear and clear))
    return found


# --- actions ---

_CODEQL = "github/codeql-action/analyze"
_PIP_AUDIT = "pypa/gh-action-pip-audit"
_OSV_SCANNER = "google/osv-scanner-action/osv-scanner-action"
# Actions that always run their tool, if they need no look at their inputs. Two of the actions of the list check
# out the code themselves, by the steps in their action.yml: bandit-action always, and govulncheck-action unless
# "repo-checkout" is false. The fuzzers clone the repository at the commit of the run (see cifuzz in
# google/oss-fuzz, continuous_integration.py). All others read what is in the folder of the job.
_ACTIONS = {
    # https://github.com/semgrep/semgrep-action is archived. It runs "semgrep ci", see above.
    "semgrep/semgrep-action": Use("Semgrep", CODE, False),
    # https://github.com/PyCQA/bandit-action ignores the exit code of Bandit, but then uploads its report, which
    # fails if there is none.
    "pycqa/bandit-action": Use("Bandit", CODE, True, fetches=True),
}
# https://github.com/zaproxy/action-baseline, action-full-scan and action-api-scan
_ZAP = frozenset({"zaproxy/action-baseline", "zaproxy/action-full-scan", "zaproxy/action-api-scan"})
_FUZZERS = {
    # https://github.com/google/clusterfuzzlite
    "google/clusterfuzzlite/actions/run_fuzzers": "ClusterFuzzLite",
    # https://github.com/google/oss-fuzz/tree/master/infra/cifuzz
    "google/oss-fuzz/infra/cifuzz/actions/run_fuzzers": "CIFuzz",
}


def osv_scanner(arguments: object) -> Use | None:
    """OSV-Scanner with these arguments of its action or its reusable workflow. None if it does not scan."""
    text = without_expressions(text_of(arguments))
    words = text.split()
    if words[:1] in (["fix"], ["update"], ["mcp"], ["help"]) or not _INFORMATION.isdisjoint(words):
        return None
    return Use("OSV-Scanner", DEPENDENCIES, _UNKNOWN not in text, _osv_scans_image(words))


def _command_of_action(tool: str, *arguments: object) -> Use | None:
    """The tool that an action starts with these inputs as its arguments."""
    text = without_expressions(" ".join(map(text_of, arguments)))
    use = _command([tool, *text.split()])
    return use and replace(use, clear=use.clear and _UNKNOWN not in text)


def _action(name: str, inputs: dict[str, object]) -> Use | None:
    if name in _ACTIONS:
        return _ACTIONS[name]
    if name == _CODEQL:  # https://github.com/github/codeql-action
        return Use("CodeQL", CODE, not is_on(inputs.get("skip-queries")))
    if name == "golang/govulncheck-action":  # https://github.com/golang/govulncheck-action
        checkout = text_of(inputs.get("repo-checkout")).strip().lower()
        return Use("govulncheck", DEPENDENCIES, True, fetches=checkout != "false" and "${{" not in checkout)
    if name == "anchore/scan-action":  # https://github.com/anchore/scan-action
        # With "fail-build: false", some versions only warn about any failure of Grype, also a crash.
        clear = (text_of(inputs.get("fail-build")).strip().lower() or "true") == "true"
        of_files = inputs.get("path") and not inputs.get("image") and not inputs.get("sbom")
        return Use("Grype", DEPENDENCIES, clear, not of_files)
    if name in _ZAP:
        # Without "fail_action" they end well after most failures of the container.
        return Use("ZAP", TESTING, text_of(inputs.get("fail_action")).strip().lower() == "true", other_code=True)
    if name == "securego/gosec":  # https://github.com/securego/gosec; without arguments it prints its help
        return _command_of_action("gosec", inputs.get("args"))
    if name == _PIP_AUDIT:  # https://github.com/pypa/gh-action-pip-audit
        use = _command_of_action("pip-audit", inputs.get("internal-be-careful-extra-flags"))
        return use and replace(use, clear=use.clear and not is_on(inputs.get("internal-be-careful-allow-failure")))
    if name == _OSV_SCANNER:  # https://github.com/google/osv-scanner-action
        return osv_scanner(inputs.get("scan-args"))
    if name in _FUZZERS:
        mode = text_of(inputs.get("mode")).strip().lower()
        if mode in ("prune", "coverage"):  # sorts the inputs of earlier runs, or measures the tests
            return None
        # A dry run ends well after an error.
        clear = "${{" not in mode and not is_on(inputs.get("dry-run"))
        return Use(_FUZZERS[name], TESTING, clear, fetches=True)
    if name == "aquasecurity/trivy-action":  # https://github.com/aquasecurity/trivy-action
        use = _trivy_action(*(text_of(inputs.get(key)).strip() for key in ("scan-type", "scanners", "format")))
        if use is None:
            return None
        scan_type = text_of(inputs.get("scan-type")).strip()
        target = text_of(inputs.get("scan-ref")).strip() or "."
        of_files = scan_type in ("fs", "rootfs") or (scan_type == "repo" and _is_local([target]))
        return replace(use, other_code=not of_files or bool(inputs.get("image-ref") or inputs.get("input")))
    if name.startswith("snyk/actions/") and name not in ("snyk/actions/setup", "snyk/actions/iac"):
        # https://github.com/snyk/actions
        use = _command_of_action("snyk", inputs.get("command") or "test", inputs.get("args"))
        return use and replace(use, other_code=use.other_code or name == "snyk/actions/docker")
    return None


def _trivy_action(scan_type: str, scanners: str, output: str) -> Use | None:
    known = "${{" not in scan_type + scanners + output
    if "${{" not in scan_type and scan_type not in ("", "fs", "repo", "image", "rootfs"):
        return None
    if "${{" not in scanners and not _trivy_scans([scanners] if scanners else [], [output]):
        return None
    return Use("Trivy", DEPENDENCIES, known)


def tools_in_action(step: dict) -> list[Use]:
    """The tools that the action of a step runs. Any version of the action counts."""
    use = _action(text_of(step.get("uses")).split("@")[0].lower(), inputs_of(step))
    return [use] if use is not None else []
