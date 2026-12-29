# Evgraph

[![CI](https://github.com/SVamseekar/evgraph/actions/workflows/ci.yml/badge.svg)](https://github.com/SVamseekar/evgraph/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-BSD_3--Clause-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![PyPI](https://img.shields.io/pypi/v/evgraph.svg)](https://pypi.org/project/evgraph/)

**Python libraries for executable governance evidence.**

Evgraph turns the records you already have—GitHub releases, Model Cards,
approvals, deployment records, dataset manifests, model-registry metadata—into
a single **Evidence Graph**, then runs clear, deterministic rules over that graph and
returns findings you can explain, export, and audit.

It is a library stack, not a hosted product:

- installable Python packages
- a small CLI for local and CI use
- adapters that read real systems (GitHub and MLflow)
- reporters for JSON, Markdown, SARIF, and OSCAL

Evgraph reports what the evidence shows. It does **not** certify legal or
regulatory compliance.

---

## Why Evgraph exists

Governance work is full of files and systems that do not talk to each other: a
review here, an approval ticket there, a registry entry somewhere else.
Reviewers still stitch those pieces together by hand.

Evgraph makes that work programmatic:

1. **Adapters** read your artifacts and build an Evidence Graph.
2. **Rules** evaluate the graph and emit leveled findings.
3. **Reporters** format those findings for people, pipelines, or standards tools.

Evgraph is not tied to one governance framework, and it is not only for AI
systems. You keep ownership of policy and judgment. Evgraph owns the graph, the checks,
and the trail of what was checked.

---

## Packages

| Package | What it is | PyPI |
| --- | --- | --- |
| [`evgraph-core`](reference/python/evgraph-core/) | Core types: graph, nodes, edges, evidence levels, rules, findings | [![PyPI](https://img.shields.io/pypi/v/evgraph-core.svg)](https://pypi.org/project/evgraph-core/) |
| [`evgraph-rules`](reference/python/evgraph-rules/) | Built-in rule pack (discoverable via entry points) | [![PyPI](https://img.shields.io/pypi/v/evgraph-rules.svg)](https://pypi.org/project/evgraph-rules/) |
| [`evgraph`](reference/python/evgraph/) | Adapters, reporters, and the `scan()` / `scan_dataset_manifest()` API | [![PyPI](https://img.shields.io/pypi/v/evgraph.svg)](https://pypi.org/project/evgraph/) |
| [`evgraph-cli`](reference/python/evgraph-cli/) | `evgraph` command-line tool | [![PyPI](https://img.shields.io/pypi/v/evgraph-cli.svg)](https://pypi.org/project/evgraph-cli/) |
| [`evgraph-ssdf`](reference/python/evgraph-ssdf/) | Framework pack: NIST SSDF 1.1, as data | Not published yet |

All packages are versioned together at **0.2.0** (see [CHANGELOG](CHANGELOG.md)).

---

## Install

Python **3.10+**, from PyPI:

```bash
pip install evgraph evgraph-cli
```

`evgraph` pulls in `evgraph-core` and `evgraph-rules` automatically.
`evgraph-cli` adds the `evgraph` command. The `evgraph` package alone does not install that command.

A missing approval timestamp stays inconclusive. The scan does not invent one.
Each package pins the other evgraph packages to its own version, so
`pip install evgraph-cli==X.Y.Z` always installs one matching set.

Optional MLflow adapter dependency:

```bash
pip install "evgraph[mlflow]"
```

To work from source instead (for contributing or pinning to a git ref):

```bash
git clone https://github.com/SVamseekar/evgraph.git
cd evgraph
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

pip install -e reference/python/evgraph-core
pip install -e reference/python/evgraph-rules
pip install -e reference/python/evgraph
pip install -e reference/python/evgraph-cli
pip install -e reference/python/evgraph-ssdf   # optional: report a release by NIST SSDF 1.1
```

---

## Dependencies

- [`evgraph-core`](https://pypi.org/project/evgraph-core/) — no runtime
  dependencies of its own
- [`evgraph-rules`](https://pypi.org/project/evgraph-rules/) — depends on
  `evgraph-core`
- [`evgraph`](https://pypi.org/project/evgraph/) — depends on `evgraph-core`
  and `evgraph-rules`, and on `pyyaml>=6.0` to read workflow files (not yet
  released); `mlflow>=2.0` is an optional extra for the MLflow
  adapter (`evgraph[mlflow]`)
- [`evgraph-cli`](https://pypi.org/project/evgraph-cli/) — depends on
  `evgraph`
- [`evgraph-ssdf`](reference/python/evgraph-ssdf/) — depends on `evgraph-cli`;
  not on PyPI yet

`pytest>=7` is required to run the test suite for any package
(`pip install "<package>[test]"`).

---

## Quickstart

### CLI

```bash
# Check model card + approval + deployment consistency
evgraph scan \
  examples/model_card_deployment/model_card.json \
  examples/model_card_deployment/approval.json \
  examples/model_card_deployment/deployment.json \
  --format markdown

# Check a dataset manifest
evgraph scan-dataset-manifest \
  examples/dataset_manifest/dataset_manifest.csv \
  --format json
```

Output formats: `json`, `markdown`, `sarif`, `oscal`.

### The evidence behind a GitHub release (not yet released)

> This command is on `main` but not in version 0.2.0 on PyPI. Install from
> source to try it.

```bash
evgraph release            # the latest release of the repository you are in
evgraph release v0.1.3 --repo SVamseekar/evgraph
```

Without a framework package, or with `--framework none`, the report looks like
this:

```text
SVamseekar/evgraph  v0.1.3  published 2026-10-04
Compared with v0.1.2

History
  Not met       v0.1.2 is not part of v0.1.3's history; 5 commits match v0.1.2 commits by content (likely rewritten)

Changes: 9
  Met           8 came through a pull request
  Not met       1 commit: no pull request linked by GitHub and merged before the release
                93354c2 "chore: snapshot local working tree for Dell sync"
  Not met       8 pull requests: no approval before merge from a second person who can push
                #2, #3, #4, #5, #6, #7, #8, #9

Checks
  Met           8 of 8 pull requests: every check that finished before merge had passed by then
  Met           v0.1.3: every check that finished before release had passed by then (13 passed, 1 skipped, 3 finished later and were not counted)

This reports what GitHub recorded. It is not a compliance verdict.
```

It needs a GitHub token: `GH_TOKEN`, `GITHUB_TOKEN`, or a login with `gh auth login`.
The token is sent only to `api.github.com`, and evgraph writes nothing to GitHub.

**Public repository:** any GitHub token works.

**Private repository:** in GitHub Actions, give the job the read permissions shown in
[the guide](#permissions-in-github-actions). On your computer, use `gh auth login`; note that this
login can also write, although evgraph only reads. Fine-grained tokens do not work, because GitHub
does not let them read checks.

- `--since TAG` chooses what to compare with. Without it, evgraph takes the
  release before.
- There is no report if the released commit, or the last commit of one of its pull
  requests, has more than 1,000 check suites. GitHub lists only 1,000, so evgraph cannot
  read all checks.
- `--format` also accepts `json`, `markdown`, `sarif` and `oscal`. With a
  framework package installed, add `--framework none` to use them.
- `--gate` returns exit code `1` for unmet expectations, and `--gate --strict`
  also when evgraph could not tell. A release without any changes does not pass
  the gate, and a first release does not pass `--gate --strict`, because there
  is no earlier release to compare it with. With a framework, plain `--gate` now
  also fails when a document or file was not found, or when a rule about
  [security tools](#known-security-tools),
  [settings and signatures](#settings-and-signatures) or
  [advisories or alerts](#vulnerabilities-and-updates) is not met, which is so for
  nearly every release. Leave rules out with `--ignore RULE`, or use
  `--framework none`.
- If you work alone, nobody else can approve your changes, so add
  `--ignore change-reviewed-by-second-person --ignore approval-covers-merged-code`.
  The findings stay in the report. Without `--strict`, the gate lets "could not
  tell" pass. An approval by an account that no longer exists is such a case,
  also when you ignore only `change-reviewed-by-second-person`.

**A report on a private repository contains private information**: usernames,
first lines of commit messages, and check names. With a framework, it also shows
file names, headings, the hosts of links, versions of languages and build tools,
compiler options, the names of files on the release, who signed the commits, the
rules of a branch, the names of required checks, which security tools the workflow
files name and what became of their runs, the names of deployment environments, the
ids of published advisories, and how many Dependabot alerts were handled. Treat it like the
repository itself. Email addresses and open alerts are never recorded.

### By framework (not yet released)

> The package `evgraph-ssdf` is not on PyPI yet. Install all five packages from
> source to try it.

With `evgraph-ssdf` installed, `evgraph release` reports by the tasks of
[NIST SSDF 1.1](https://doi.org/10.6028/NIST.SP.800-218), a list of 42 tasks
for secure software development. This is a part of a report; `...` marks the
questions that are left out here:

```bash
evgraph release v0.2.0 --repo SVamseekar/evgraph --framework ssdf
```

```text
SVamseekar/evgraph  v0.2.0  published 2026-12-23
Compared with v0.1.3
NIST SSDF 1.1. The mapping was not reviewed by an expert.

Who changed the code, and did someone else look?
  PS.1.1  No second person who can push approved any of 3 changes before merge: #10, #11, #12.
          3 of 3 commits are signed by GitHub itself, which signs changes made on its website. This
          does not show who made them.
          No rule on the branch main asks for an approval, or blocks a force push or deletion (as of
          today, not at the release).
          No rule on tags in this repository (as of today, not at the release).
          Reason: not there.
  Not visible from here:
  PW.7.2  No second person who can push approved any of 3 changes before merge: #10, #11, #12.
          Evgraph did not recognize a code analysis tool in the workflow runs of the released
          commit. 14 other checks ran, for example GitHub Release, Publish evgraph-cli to PyPI and
          Publish evgraph-rules to PyPI.
          Reason: not there.
  PW.7.1  No rule on the branch main asks for an approval before a merge (as of today, not at the
          release).
          No rule on the branch main requires a status check or results of code scanning (as of
          today, not at the release).
          No code review rule found under the English names evgraph knows, in the top folder,
          .github/ or docs/.
          Reason: not there.
  PO.2.1  No rule on the branch main asks for a review by a code owner (as of today, not at the
          release).
          No CODEOWNERS file in .github/, the top folder or docs/.
          Reason: not there.

...

Can users check what they download?
  Not visible from here:
  PS.2.1  GitHub listed no attestation for the release files that evgraph asked about, and its
          answer does not say whether there are none or whether it did not show them (as of today,
          not at the release).
          The release is not immutable: its files can still be changed.
          None of the 8 files on the release is named like a checksum file (as of today, not at the
          release).
          None of the 8 files on the release is named like a signature (as of today, not at the
          release).
          Reason: not there; not allowed to look.
  PS.3.1  The release is not immutable: its files can still be changed.
          Reason: not there.
  PS.3.2  GitHub listed no attestation for the release files that evgraph asked about, and its
          answer does not say whether there are none or whether it did not show them (as of today,
          not at the release).
          None of the 8 files on the release is named like an SBOM (as of today, not at the
          release).
          Reason: not there; not allowed to look.

...

What happens when someone finds a vulnerability?
  RV.1.3  Security policy: SECURITY.md.
          Found only. Does not show that anyone answers.
  Not visible from here:
  RV.1.1  GitHub did not show evgraph the Dependabot alerts (as of today, not at the release).
          Private vulnerability reporting is switched off (as of today, not at the release).
          Reason: not there; not allowed to look.
  RV.1.2  Evgraph did not recognize a known security tool in a workflow file at the release that has
          a schedule.
          Reason: not there.
  RV.2.1  There is no published advisory to compare (as of today, not at the release).
          No published advisory. This does not say whether there were vulnerabilities (as of today,
          not at the release).
          Reason: not there.
  RV.2.2  No published advisory (as of today, not at the release).
          GitHub did not show evgraph the Dependabot alerts (as of today, not at the release).
          Reason: not there; not allowed to look.

...

Cannot be seen in a repository: 12 tasks
  PO.1.1, PO.1.3, PO.2.2, PO.2.3, PO.5.2, PW.1.3, PW.4.2, PW.9.1, RV.3.1, RV.3.2, RV.3.3, RV.3.4

This reports what evgraph could see. It is not a compliance verdict.
```

A task with evidence shows the strongest that was found, which changes it covers
and what it does not show. "Recorded by GitHub" means that GitHub itself recorded
it, "Found and cross-checked" that something was found and another record agrees
with it, and "Found only" that nothing else confirms it. A task without evidence
says why.

- **30 of the 42 tasks have rules.** The other 12 cannot be seen in a repository at
  all. For 21 of the 30 the report can show something that GitHub itself recorded,
  such as an approval, the run of a security tool or a branch rule. For RV.2.1 it can
  compare advisories with GitHub's reviewed database. The other 8 can only say "Found
  only".
- "As of today, not at the release" marks what may have changed since the
  release, such as the files attached to it, the settings of the repository, and its
  advisories and alerts.
- NIST did not make or endorse the pack, and no expert has reviewed the mapping.
- There is no score. A report does not say whether a project follows the SSDF.

`--framework` chooses what to report by:

| Option | Report |
| --- | --- |
| not given | The one installed framework, or the plain report when none is installed. With several installed, an error lists them. |
| `--framework ssdf` | That framework, in its newest installed version |
| `--framework ssdf@1.1` | That version |
| `--framework none` | The plain report |

With a framework, only text output is available. `--gate` still counts the
findings of every rule, also of rules that the framework report does not show.
When the gate fails, evgraph prints up to five reasons to stderr.
`--framework none --format json` lists the findings of every rule except those
about security tools, documents, files, settings, signatures, advisories, alerts and
updates, which speak only when a framework is used.

**Plain `--gate` now also fails when a document or file was not found, or when a
rule about security tools, settings, signatures, advisories or alerts is not met**,
which is so for nearly every release. A project without a published advisory is such
a case, and one that uses only tools that evgraph does not know can be another.
`--gate --strict` also fails when evgraph could not tell. What this means for security
tools is [below](#known-security-tools). Leave rules out with `--ignore RULE`, or use
`--framework none`. The ids of the rules are in the
[list of rules](reference/python/evgraph-rules/README.md#main-features).

#### Documents and files

Only for a report by framework, evgraph also looks for documents and files at the
release tag.

**Places.** Evgraph searches these places for documents:

- the files directly in the top folder and in `.github/`
- `docs/`, `doc/`, `adr/`, `adrs/` and `decisions/` at the top, with all their
  subfolders

If none is found there, the report mentions a document with a matching name in
another place as "Related". It does not count.

**Names.** Evgraph knows English names only. It looks for these words in the file
name, and in the headings of Markdown and reStructuredText files. Capital
letters, `-` and `_` make no difference. The same words in ordinary text do not
count.

| Document | Words in the file name or a heading |
| --- | --- |
| Security policy | "security policy", "reporting a vulnerability", "vulnerability disclosure"; also a file named only `SECURITY` in the top folder, `.github/`, `docs/` or `doc/` |
| Threat model | "threat model" |
| Security requirements | "security requirements" |
| Secure coding standard | "secure coding" |
| Code review rule | "code review" |
| Security test plan | "security testing", "security test plan", "fuzzing" |
| List of security tools | "security tools" |
| Security criteria | "security criteria" |
| Description of secure settings | "hardening", "secure configuration", "security settings" |
| Style guide | "style guide", "coding style", "code style", "coding standard" |
| Security decision record | "security", "vulnerability" or "threat" in a heading of a file in a folder `adr`, `adrs` or `decisions`, at the top or inside `docs/` or `doc/` |

What to know about the answers:

- **The content is not judged.** "Found" means that a document with such a name
  or heading exists and has some text. An empty one, or GitHub's unfilled
  template of a security policy, does not count.
- **Changelogs are left out**: files and folders named like `CHANGELOG`,
  `CHANGES`, `HISTORY`, `NEWS` or `release-notes`, also with a version or "old"
  after the name.
- **Links in a document are not opened.** The report names at most two of the
  hosts they lead to, and at most three files.
- **"Could not tell" is not "not there".** Evgraph says that it could not tell when
  GitHub sent only part of the list of files, when a document has a matching name
  but was not opened, such as a PDF, or when something could hide a document: a
  link or submodule in a searched place, which evgraph does not follow, or a
  Markdown or reStructuredText file that evgraph did not read. It does not read a
  file that is too large (over 512,000 bytes), not text, or beyond the first 2,000
  documents.
- **The owner's security policy is as of today.** Only if the repository has no
  security policy and no `SECURITY` file of its own does evgraph look in the
  owner's public `.github` repository. It reads that repository as it is now, not
  as it was at the release.

Evgraph also looks for these files:

| File | Where, and what evgraph reads |
| --- | --- |
| `CODEOWNERS` | `.github/`, the top folder or `docs/`. Owners are counted, not named |
| Lockfile, such as `uv.lock` or `package-lock.json` | Top folder. Known by its name only |
| Version file, such as `.python-version` or `go.mod` | Top folder. Counts if it names an exact version of a tool |
| `Makefile`, `CMakeLists.txt`, `meson.build`, `configure.ac` | Top folder. Safety options of the compiler, for C and C++ only |
| Checksum, signature and SBOM files | Files on the release. Known by their names only; nothing is downloaded. As of today, unless GitHub marks the release as immutable |

**The review of a threat model (PW.2.1).** For at most three threat models,
evgraph looks for the commit that last changed the text, and for an approval of
its pull request. It compares each of the last 30 commits that touched the file
with all its parents. It names a commit only if the text that commit left is the
released one, and only if the pull request behind it did not leave the text as it
was. Otherwise it says that it could not tell, for example when the file was only
moved.

#### Known security tools

Only for a report by framework, evgraph also looks for security tools that it knows.
This is the list of 2026-12-26:

| Tool | Command or action that evgraph recognizes |
| --- | --- |
| **Code analysis** | |
| CodeQL | `github/codeql-action/analyze`, and GitHub's default setup, which has no workflow file |
| Semgrep | `semgrep scan`, `semgrep ci`, `semgrep/semgrep-action` |
| Bandit | `bandit`, `PyCQA/bandit-action` |
| gosec | `gosec`, `securego/gosec` with `args` |
| Snyk Code | `snyk code test`, also as the `command` of an action in `snyk/actions` |
| **Dependency scanning** | |
| govulncheck | `govulncheck`, also with `go run`; `golang/govulncheck-action` |
| OSV-Scanner | `osv-scanner scan`, `google/osv-scanner-action`, also its reusable workflow |
| pip-audit | `pip-audit`, `pypa/gh-action-pip-audit` |
| npm audit | `npm audit`, but not `npm audit fix` or `npm audit signatures` |
| Trivy | `trivy fs`, `trivy repo`, `trivy image` and `aquasecurity/trivy-action`, if they look for vulnerabilities |
| Grype | `grype`, `anchore/scan-action` |
| Snyk | `snyk test`, and the actions in `snyk/actions` except `setup` and `iac` |
| **Security testing** | |
| ZAP | `zaproxy/action-baseline`, `zaproxy/action-full-scan`, `zaproxy/action-api-scan` |
| Go fuzzing | `go test` with `-fuzz` |
| cargo-fuzz | `cargo fuzz run` |
| ClusterFuzzLite, CIFuzz | their action `run_fuzzers` |

**How a tool is recognized.** Evgraph reads the workflow files at the released commit
and looks for steps with one of these commands or actions. Then it asks GitHub for the
runs of these files on that commit and finds the same steps in GitHub's record. A tool
is never taken from the name of a job: a job named "CodeQL" can do anything. For
CodeQL's default setup, GitHub's own record of the run is enough.

This is a part of a report:

```bash
evgraph release v2.108.0 --repo cli/cli --framework ssdf
```

```text
  PO.3.3  CodeQL and govulncheck ran and finished on the released commit.
          Recorded by GitHub. Does not show that records are complete, reviewed or kept.
```

What to know about the answers:

- **"Ran and finished" says nothing about what the tool found.** Evgraph does not read
  the results. It also does not say that anybody looked at them.
- **A tool that is not on the list is not recognized.** Neither is a tool that starts
  in another way, for example in a script file, with `make`, in an action of the
  repository or in a container. The report then says that evgraph did not recognize a
  tool. It does not say that there was none.
- **Evgraph says "could not tell" when the record does not settle it.** For example:
  - The step failed. Many tools fail when they find a problem, but something else can
    have gone wrong.
  - The file can hide a failure, for example with `continue-on-error` or `|| true`.
    `semgrep ci` hides its own errors unless it has `--no-suppress-errors`. So can the
    ZAP actions without `fail_action: true`, and `anchore/scan-action` with
    `fail-build: false`.
  - The run may have looked at other code: a pull request started it, or the job checks
    out another commit or repository, or does not check out this one before the tool runs.
    `PyCQA/bandit-action`, `golang/govulncheck-action` (unless `repo-checkout` is
    `false`), OSV-Scanner's reusable workflow and the fuzzing actions fetch the code
    themselves.
  - The tool looks at a container image, a list of parts (SBOM), a website or a remote
    repository. This is always so for ZAP, `trivy image` and `snyk/actions/docker`, and for
    Grype unless it is pointed at files. Evgraph cannot see whether an image or a website
    was made from the released commit.
  - GitHub no longer shows the run or its steps. It deletes them after some time.
    When the release is older than 90 days, evgraph therefore does not say "not there"
    about the runs of the released commit.
- **Scheduled scans are those of today**, not of the day of the release. Evgraph asks
  for the newest completed scheduled run of each workflow file at the release that has
  a schedule and names a known tool. The run may have looked at newer code than that of
  the release. A scheduled scan of an image or a website counts too, and the report then
  says that it may have checked other code. A scan by a ZAP action counts only with
  `fail_action: true`. Without it, the answer is "could not tell". Evgraph does not look
  for a schedule that was added after the release.
  "Not there" means that evgraph did not recognize a known tool in a workflow file at the
  release that has a schedule, or that GitHub lists no completed scheduled run of the files
  in which it did. Sometimes evgraph could not tell, for example when:
  - CodeQL's default setup ran on the released commit, or may have. It can have a
    schedule, and GitHub does not mark its scheduled runs. It may have run when GitHub
    did not show the runs of the released commit or listed only a part of them, or when
    the release is older than 90 days, because GitHub deletes old runs.
  - A file with a schedule names no tool itself, but can start another workflow file
    that does.
- **Required checks are those of today too.** Evgraph reads which checks the rules of
  the branch require, and looks on the released commit for a job of that name that
  names a known tool. If a job without one can have the same name, evgraph could not
  tell. In rules that require results of code scanning, it knows only CodeQL.
- **A test folder counts by its name only**: `test`, `tests`, `spec` or `__tests__` in
  the top folder.

Known limits:

- Evgraph reads the newest 10 runs of each workflow file, and asks for the scheduled runs
  of at most 20 files. A workflow file that is very long or deeply nested is not read. If
  something was left out, evgraph does not say "not there" about what it can hide.
- Evgraph reads the commands of a step, but does not run them. It can miss a tool whose
  name is in a variable, or a script that puts other code in an unusual folder. It knows a
  checkout of this repository only by `actions/checkout`. If a script fetches the code,
  the answer is "could not tell".
- A step that checks out other code counts even if GitHub skipped it. The answer is then
  "could not tell".
- The 90 days count from the day the release was published. If the released commit is
  much older, GitHub may have deleted runs without evgraph noticing.
- A required check is known only by its name. If another app reports a check of the same
  name, evgraph notices that only when this check is on the released commit.

**How many requests this needs.** Most releases need a few more: one for the list of
runs, at least one for each run that evgraph reads, and about two for each file with a tool
and a schedule. In seven releases tried, it was 1 to 14 requests out of 40 to 406 in all.

**The gate.** Each of the 11 rules can make plain `--gate` fail, when its answer is "not
there": no known tool, no scheduled scan, no rule that requires one, or no test folder.
"Could not tell" makes only `--gate --strict` fail. A scan step that failed is such a
case, so these rules let it pass plain `--gate`. The ids are in the
[list of rules](reference/python/evgraph-rules/README.md#main-features).

#### Settings and signatures

Only for a report by framework, evgraph also asks GitHub for these:

| What | What evgraph looks for |
| --- | --- |
| Rules of the branch | Whether they ask for an approval or a review by a code owner, and whether they block a force push or deletion. From rulesets and classic branch protection together |
| Rules of the release tag | Whether they block its update, its deletion or a force push |
| Signatures | Whether GitHub verified a signature by a person on a commit of the release, or the signature of its tag |
| Immutable release | Whether GitHub marks the release as immutable |
| Attestations | Whether GitHub lists attestations for the files on the release, and of which type |
| Deployment environments | Whether one has required reviewers, a wait timer or a limit on branches or tags |
| Private vulnerability reporting | Whether it is switched on |

What to know about the answers:

- **One branch is judged**: the one that most pull requests of the release were
  merged into. Without pull requests it is the default branch. The report names
  it.
- **Settings are of today**, not of the day of the release. So is the list of
  attestations.
- **Who may bypass a rule is not visible.** A rule that asks for an approval does
  not show that every change had one.
- **A rule that GitHub does not show is "could not tell", not "no rule".** For
  example, GitHub can say that a branch is protected without showing this token
  how.
- **GitHub signs changes made on its website**, such as a merge with the merge
  button. Such a signature does not show who made the change, so evgraph does not
  count it as one by a person.
- **A release attestation is not build provenance.** GitHub makes one for each file
  of an immutable release. It says nothing about how the file was built.
- **Evgraph verifies no attestation.** It reports what GitHub lists. To check
  one yourself, use `gh attestation verify`.
- **Evgraph asks about at most 100 files of a release.** If GitHub
  gave an answer for some files only, the report says how many have none.
- **Protection rules by GitHub Apps are not seen** in the deployment environments.

#### Vulnerabilities and updates

Only for a report by framework, evgraph also asks GitHub for these:

| What | What evgraph looks for |
| --- | --- |
| Published security advisories of the repository | Whether there are any, and whether they have a severity |
| GitHub's reviewed database, the [GitHub Advisory Database](https://github.com/advisories) | Whether its record of the same advisory has the same severity and, where one is named, a fixed version in common |
| Fixed versions | Whether a release on GitHub has the number of a fixed version that an advisory names |
| Dependabot alerts that were handled | How many are fixed and how many dismissed, and the date of the last one |
| Dependency updates | Whether Dependabot or Renovate updated components, workflows or actions in a merged pull request of the release |

What to know about the answers:

- **Open alerts are never asked for, recorded or shown.** An open alert can tell an
  attacker where to look. When evgraph could read the handled alerts, the report
  says that it does not show open ones. It says so whether or not there are any.
- **Handled alerts are only counted.** The report gives their number and the date of
  the last one, not the package or the vulnerability. It does not show that a
  dismissal was right.
- **What GitHub does not show is "could not tell", not "none".** This is also the
  answer about alerts when Dependabot alerts are switched off.
- **No published advisory does not mean that there were no vulnerabilities.** It
  means only that the repository has published none on GitHub.
- **The database is asked by package.** Evgraph asks for the records of the packages
  that the advisories name, and compares those with the same id. If an advisory has no
  record there, the report says so.
- **The database is not always a second opinion.** Its record is often made from the
  project's own advisory. That the two agree does not show that either is right.
- **Fixed versions are compared with releases by number only.** This does not show
  that the release holds the fix. In a repository with several packages, the release
  can be one of another package. Only numbers of two or more parts are compared, such
  as `1.2`, and `1.2` counts as the same as `1.2.0`.
- **Not every number in an advisory is a fixed version.** In `>=1.0.5 <1.1.0`,
  evgraph does not take `1.1.0` as one, nor any other number behind `<`, `<=`, `≤` or
  `>`. It leaves out what it cannot read whole, such as `1.2.x`. If no other number
  helps, evgraph calls the fixed version unclear.
- **Only updates by Dependabot and Renovate are recognized**, and only under their
  usual accounts, `dependabot[bot]` and `renovate[bot]`. Evgraph goes by common file
  names, such as `package.json`, `uv.lock` or a workflow in `.github/workflows/`, and
  reads the first 100 files of each pull request. If it recognizes no update, the
  answer is "could not tell", because someone may have made one in another way.
- **Advisories and alerts are those of today**, not of the day of the release.

#### Permissions in GitHub Actions

```yaml
permissions:
  contents: read
  pull-requests: read
  checks: read
  statuses: read
  actions: read                # optional, asked for only in a report by framework
  attestations: read           # optional, asked for only in a report by framework
  vulnerability-alerts: read   # optional, asked for only in a report by framework
env:
  GH_TOKEN: ${{ github.token }}
```

These keys belong to the job. On a private repository evgraph stops without the first four. The last
three are optional. On a private repository, GitHub does not show the deployment environments and
workflow runs without `actions: read`, and does not show the attestations without
`attestations: read`. The report by framework is still made, and its first lines name a missing
permission that evgraph needed. Without the workflow runs, evgraph could not tell which security
tools ran.

Without `vulnerability-alerts: read`, GitHub does not show the handled Dependabot alerts. The report
is still made. The tasks about alerts then name this permission; the first lines of the report do not.

If your job needs other permissions, list them too: GitHub sets every permission that is not listed
to `none`.

### CI Promotion Gate

Promotion scans are report-only by default, so CI can collect Markdown, SARIF,
or OSCAL evidence without blocking a build:

```bash
evgraph scan-promotion \
  --model-card examples/model_card_deployment/model_card.json \
  --approval examples/model_card_deployment/approval.json \
  --deployment examples/model_card_deployment/deployment.json \
  --format sarif > evgraph-promotion.sarif
```

Add `--gate` to return exit code `1` for unmet evidence expectations, and
`--gate --strict` to also trip on inconclusive findings. The gate also fails
when a scan produces no findings at all (for example an empty manifest), since
nothing was checked. Exit code `2` means the scan itself could not run. Gate results are CI
signals over Evgraph findings, not compliance verdicts. See
[`examples/promotion_gate/`](examples/promotion_gate/) for a reviewer-pack and
GitHub Actions example.

### Python

```python
from evgraph import scan

report = scan(
    model_card_path="examples/model_card_deployment/model_card.json",
    approval_path="examples/model_card_deployment/approval.json",
    deployment_path="examples/model_card_deployment/deployment.json",
)

print(report.to_json())
for finding in report.findings:
    print(finding.rule_id, finding.outcome, finding.level)
```

### Examples

```bash
python examples/model_card_deployment/run.py
python examples/dataset_manifest/run.py
python examples/full_demo/run.py
# Promotion gate CI/reviewer-pack docs:
# examples/promotion_gate/
```

---

## What you get

### Evidence Graph

Adapters produce an immutable directed graph of typed facts
(`EvidenceNode` / `EvidenceEdge`). That graph is the shared intermediate form
every rule and reporter understands.

### Evidence levels

Every node and finding carries a level of certainty:

`STRUCTURAL` → `CONSISTENCY` → `HEURISTIC` → `INTERPRETIVE`

Findings never claim more certainty than the evidence they cite. Levels are
only lowered as reasoning gets less certain—never raised.

### Findings, not pass/fail stamps

Rules return explainable outcomes with citations back into the graph (for
example expectation met / not met / inconclusive). You always see *why*, not
only a green or red badge.

### Built-in adapters and reporters

| Adapters | Reporters |
| --- | --- |
| Model Card + approval + deployment (JSON) | JSON |
| Dataset manifest (CSV) | Markdown |
| MLflow model registry | SARIF |
| GitHub release (not yet released) | OSCAL Assessment Results |
| | Text (not yet released) |

### Extensible rules

Third-party rule packs register under the `evgraph.rules` entry-point group.
Install a pack; `scan()` picks it up—no changes to core packages required.

### Framework packs (not yet released)

A framework pack is a data file that links the tasks of a framework to rules. It
holds no code, and registers under the `evgraph.packs` entry-point group. The
format is in the [plugin specification](docs/specs/PES-v0.1.md).

---

## Who it is for

- **Developers** who want to see what the record shows about their releases
- **ML / platform engineers** who want governance checks in CI and local tooling
- **Model risk and governance teams** who need machine-readable evidence trails
- **Tool authors** who want to plug new artifact types (adapters) or policies (rules)

---

## What Evgraph is not

- Not a compliance certification authority or legal expert system
- Not a SaaS dashboard, workflow engine, or document management product
- Not a replacement for MLflow, OpenTelemetry, or your source of truth systems—
  it integrates with them through adapters
- Not an LLM wrapper: evaluation is deterministic by default

For the full boundary list, see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Documentation

| For | Start here |
| --- | --- |
| Using the libraries | This README and `examples/` |
| Design principles and decisions | [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) |
| Product roadmap | [`docs/ROADMAP.md`](docs/ROADMAP.md) |
| Normative specs (graph, rules, adapters, reporting, plugins) | [`docs/specs/`](docs/specs/) |
| Standards notes (OSCAL, MLflow, prior art) | [`docs/research/`](docs/research/) |
| Contributing | [`CONTRIBUTING.md`](CONTRIBUTING.md) |
| Releases | [`CHANGELOG.md`](CHANGELOG.md) |
| Publishing to PyPI (maintainers) | [`docs/publishing.md`](docs/publishing.md) |

---

## Project layout

```
evgraph/
  docs/                 Architecture, roadmap, specs, research
  reference/python/     Installable packages (evgraph-core, evgraph-rules, evgraph, evgraph-cli, evgraph-ssdf)
  examples/             Runnable end-to-end demos
```

---

## Development

```bash
source .venv/bin/activate
pip install pytest "jsonschema>=4"

pytest reference/python/evgraph-core -q
pytest reference/python/evgraph-rules -q
pytest reference/python/evgraph -q
pytest reference/python/evgraph-cli -q
pytest reference/python/evgraph-ssdf -q
```

CI runs the same suite on Python 3.10–3.12.

---

## Versioning

Semantic Versioning. Monorepo releases use annotated tags (`v0.1.0`, …).
All five packages share a version for each release train. Maintainers: see
[`docs/publishing.md`](docs/publishing.md) (tag → Trusted Publishing → PyPI).

---

## Getting help

Ask questions and report bugs via
[GitHub Issues](https://github.com/SVamseekar/evgraph/issues). There is no
separate mailing list or chat yet — Issues is the single place discussion
happens.

---

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md)
and the [Code of Conduct](CODE_OF_CONDUCT.md). Security reports:
[SECURITY.md](SECURITY.md).

---

## Citation

Use [`CITATION.cff`](CITATION.cff) if you cite Evgraph in academic or industry work.

---

## License

[BSD 3-Clause](LICENSE).
