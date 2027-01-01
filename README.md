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
The token is sent only to `api.github.com`, and evgraph writes nothing to GitHub. These are all the
hosts that evgraph contacts for a release:

| Host | When | Token |
| --- | --- | --- |
| `api.github.com` | Always | Yes |
| `release-assets.githubusercontent.com` | Only with a framework, for the content of [checksum and SBOM files](#documents-compared-with-records) | Never |
| `pypi.org`, `registry.npmjs.org` | Only with a framework and the option [`--package-sites`](#pypi-and-npm) | Never |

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
- `--package-sites` also asks [PyPI and npm](#pypi-and-npm) about the package of the release.
  It needs a framework.
- `--format` also accepts `json`, `markdown`, `sarif` and `oscal`. With a
  framework package installed, add `--framework none` to use them.
- `--gate` returns exit code `1` for unmet expectations, and `--gate --strict`
  also when evgraph could not tell. A release without any changes does not pass
  the gate, and a first release does not pass `--gate --strict`, because there
  is no earlier release to compare it with. With a framework, plain `--gate` now
  also fails when a document or file was not found, when a rule about
  [security tools](#known-security-tools),
  [settings and signatures](#settings-and-signatures) or
  [advisories or alerts](#vulnerabilities-and-updates) is not met, or when one that
  [compares documents, files, code owners or packages with other
  records](#documents-compared-with-records) is not met, which is so for nearly every
  release. Leave rules out with `--ignore RULE`, or use `--framework none`.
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
ids of published advisories, how many Dependabot alerts were handled, which tools a secure
coding standard names, which pull requests security decision records link to, the names and
versions of some components in an SBOM, and which pull requests code owners approved. With
`--package-sites` it also shows the name and version of the package, and the repositories that its
provenance names. Treat it like the repository itself. Email addresses and open alerts are never
recorded.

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
          Evgraph found no CODEOWNERS file to compare with approvals.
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
          Evgraph found no checksum file on the release to compare (as of today, not at the
          release).
          PyPI and npm were not checked. The option --package-sites switches this on.
          Reason: not there; not allowed to look; did not look.
  PS.3.1  The release is not immutable: its files can still be changed.
          Reason: not there.
  PS.3.2  GitHub listed no attestation for the release files that evgraph asked about, and its
          answer does not say whether there are none or whether it did not show them (as of today,
          not at the release).
          None of the 8 files on the release is named like an SBOM (as of today, not at the
          release).
          Evgraph found no SBOM file on the release to compare (as of today, not at the release).
          PyPI and npm were not checked. The option --package-sites switches this on.
          Reason: not there; not allowed to look; did not look.

...

What happens when someone finds a vulnerability?
  RV.1.3  Security policy: SECURITY.md.
          SECURITY.md names private reporting on GitHub, but it is switched off (as of today, not at
          the release).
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
  such as an approval, the run of a security tool or a branch rule. For PW.1.2, PW.5.1
  and RV.1.3 it can say "Found and cross-checked", because evgraph
  [compares the document with a record](#documents-compared-with-records). The other 6
  can only say "Found only". One of them is RV.2.1: evgraph compares advisories with
  GitHub's reviewed database, but that is often filled from the project's own advisory,
  so it is no independent record. Three of the 21 also have such comparisons: PO.2.1 for
  code owners, PS.2.1 for checksum files and packages, and PS.3.2 for SBOM files and
  packages. If GitHub itself recorded nothing for them, they can still say "Found and
  cross-checked".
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
updates, and those that compare one record with another. These speak only when a
framework is used.

**Plain `--gate` now also fails when a document or file was not found, when a rule about
security tools, settings, signatures, advisories or alerts is not met, or when one that
compares documents, files, code owners or packages with other records is not met**,
which is so for nearly every release. A project without a published advisory is such a
case, and one that uses only tools that evgraph does not know can be another. `--gate
--strict` also fails when evgraph could not tell. What this means for security tools is
[below](#known-security-tools), and for the comparisons
[here](#documents-compared-with-records). Leave rules out with `--ignore RULE`, or use
`--framework none`. The ids of the rules are in the [list of
rules](reference/python/evgraph-rules/README.md#main-features).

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
  template of a security policy, does not count. Some documents and files are also
  [compared with other records](#documents-compared-with-records).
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
| `CODEOWNERS` | `.github/`, the top folder or `docs/`. The report counts the owners and does not name them as owners. Owners in lines that GitHub skips are not counted, such as a line whose pattern has a `[` without a backslash, so the number can be smaller than what you count in the file. Evgraph also [compares them with approvals](#documents-compared-with-records) |
| Lockfile, such as `uv.lock` or `package-lock.json` | Top folder. Known by its name. Evgraph reads the content of some lockfiles only [to compare an SBOM](#documents-compared-with-records) |
| Version file, such as `.python-version` or `go.mod` | Top folder. Counts if it names an exact version of a tool |
| `Makefile`, `CMakeLists.txt`, `meson.build`, `configure.ac` | Top folder. Safety options of the compiler, for C and C++ only |
| Checksum files | Files on the release, known by their names: with `checksums`, `sha256sums` or `sha512sums` in the name, ending in `.sha256`, `.sha512` or `.sha256sum`, or named `sha256.sum`. Their content is read only [to compare it](#documents-compared-with-records). As of today, unless GitHub marks the release as immutable |
| SBOM files | Files on the release, known by their names: ending in `.spdx`, `.sbom`, `.cdx.xml`, `-sbom.json`, or in `.json` after `.spdx`, `.cdx`, `.cyclonedx`, `.sbom`, `.bom` or `.syft`; or named `bom.json`, `sbom.json` or `sbom-*.json`. Their content is read only [to compare it](#documents-compared-with-records). As of today, unless GitHub marks the release as immutable |
| Signature files | Files on the release, known by their names only and not downloaded. As of today, unless GitHub marks the release as immutable |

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
- **The database does not count as a second opinion.** Its record is often made from the
  project's own advisory. That the two agree does not show that either is right, so the
  report says "Found only".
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

#### Documents compared with records

Only for a report by framework, evgraph also makes seven comparisons. Each compares a document,
a file or a package with another record:

| What | Compared with | What a match shows | What it does not show |
| --- | --- | --- | --- |
| Security policy (RV.1.3) | GitHub's setting for private vulnerability reporting | The policy asks for reports through private reporting, and that is switched on today | That anyone reads or answers the reports |
| Checksum files on the release (PS.2.1) | The SHA-256 that GitHub recorded for each file of the release | For the files that the report counts, the checksum file states the values that GitHub recorded. So it speaks of the same files | Who built the files, or who wrote the checksums. Someone who can replace both can make them match |
| Secure coding standard (PW.5.1) | The workflow runs of the released commit | A code analysis tool that the standard names ran and finished | That the rest of the standard is followed, or what the tool found |
| Security decision record (PW.1.2) | The pull requests of this repository | A pull request that the record links to was merged before the release | That the change does what the record says, or that it went into the released branch |
| SBOM files on the release (PS.3.2) | The lockfile in the top folder | The components that evgraph compared have a version that the lockfile has | That the SBOM names every component, or that the release was built with this lockfile. If a tool made the SBOM from the lockfile, the match says little |
| `CODEOWNERS` (PO.2.1) | The approvals of the pull requests in the release | In at least one pull request, each changed file that has owners has an approval by one of them. Files that the author owns are left out | That every pull request was approved, or that GitHub asked for these approvals or required them |
| Package on PyPI or npm (PS.2.1 and PS.3.2), only with [`--package-sites`](#pypi-and-npm) | This repository; for npm also the released commit | The site lists provenance for the package that names this repository. On PyPI, one file with such provenance is enough, if evgraph finds no other origin and could read all provenance that it asked for. The report says how many have it | That the provenance is genuine: evgraph checks no signature |

This is a part of a report:

```bash
evgraph release v2.108.0 --repo cli/cli --framework ssdf
```

```text
  PS.2.1  GitHub lists attestations for 22 of 22 release files: provenance for 21, release for 22
          (as of today, not at the release).
          GitHub marks the release as immutable: its tag and files cannot be changed. The release
          can still be deleted.
          The release has a file that is named like a checksum file: gh_2.108.0_checksums.txt.
          None of the 22 files on the release is named like a signature.
          The checksum file states the SHA-256 that GitHub recorded for 21 of 22 release files.
          PyPI and npm were not checked. The option --package-sites switches this on.
          Recorded by GitHub. Does not show that a signature or the provenance on a package site is
          genuine, or who built files whose checksums match; a release attestation is not build
          provenance.
...
  RV.1.3  Security policy: .github/SECURITY.md. Links to github.com, pkg.go.dev and 1 more were not
          opened.
          .github/SECURITY.md names private reporting on GitHub, and it is switched on (as of today,
          not at the release).
          Found and cross-checked. Does not show that anyone answers.
```

"21 of 22" is a match for every file that can have one here: a checksum file does not count
for itself.

**What evgraph recognizes**

- **Security policy.** A link to `security/advisories/new` of this repository, or to its
  security page in a sentence that says "Report a vulnerability". Also English phrases, such as
  "private vulnerability reporting" in a request to the reader, or "please open a draft security
  advisory".
  - Without a link, the phrase must be tied to GitHub or to the repository, as in "GitHub's
    private vulnerability reporting". Or nothing that evgraph takes for another way may be near
    it, such as an email address, another platform or another team. "Please submit a security
    advisory to security@example.org" does not count.
  - If the sentence, or the one after it, holds a "not", an "if enabled", a "soon" or the like,
    evgraph mostly says that it could not tell whether the policy asks for it. It looks for a
    list of English words and a few short ones of other languages, so it can miss a denial in
    unusual words.
  - Fenced code blocks and `<pre>` blocks in Markdown do not count.
  - If the policy is the one in the owner's `.github` repository, a relative link is not enough,
    because it can lead to the advisories of that repository.
- **Checksum files.** SHA-256 only, in the forms that `sha256sum`, `shasum`, BSD tools and
  `certutil` write, or one bare value in a file named after the file it speaks of, such as
  `app.zip.sha256`. Evgraph reads at most 30 checksum files, each of at most 1 MB and 5,000
  lines. Files that GitHub recorded no SHA-256 for are left out. If the name of the file names
  another algorithm with values of the same length, such as SHA3-256 or BLAKE3, evgraph leaves
  the file out. If a line without a value names one, evgraph leaves out the values below that do
  not name their algorithm themselves, until a line names SHA-256.
- **Secure coding standard.** The names of the five code analysis tools that evgraph knows:
  CodeQL, Semgrep, Bandit, gosec and Snyk Code. A name counts wherever it stands, also in "we
  do not use Bandit" or in a code block, but "Snyk Code" must stand on one line. If the
  standard names several tools, one that ran is enough, and the report says which. How evgraph
  recognizes a run is [above](#known-security-tools).
- **Security decision record.** Whole addresses of this repository only, such as
  `https://github.com/OWNER/REPO/pull/7` or `.../issues/7`. "#7" and relative links do not
  count. Evgraph looks up the first 20 different numbers, over all records together. Issues use
  up a place too, but are not compared. If one linked pull request was merged, that is a match,
  also when others were not.
  - A pull request that changed only security decision records does not count: it can be the
    one that added the record.
  - A pull request that was merged into another branch counts. Evgraph does not check the
    branch.
- **SBOM files.** CycloneDX, SPDX 2 and Syft, each in JSON. XML and other forms are not read.
  - Evgraph reads at most 20 SBOM files, each of at most 10 MB, and 40 MB together. It puts the
    components of all of them together.
  - It compares them with these lockfiles, in the top folder only and each of at most 10 MB:
    `go.mod`, `package-lock.json`, `npm-shrinkwrap.json`, `Cargo.lock`, `uv.lock` and
    `poetry.lock`. If the top folder has both npm files, or both Python files, only one of them is
    compared.
  - If evgraph did not read one of these lockfiles, and the SBOM has components of its language,
    there is no match, also if another lockfile agrees. That can be because of the size or form of
    the file, because it is a link, or because GitHub did not show it. The report names the file, or
    some of them if there are many, and the answer is "could not tell", unless there is a
    disagreement. What the SBOM says that it is about and Go's standard library do not count as such
    components, nor does what another lockfile shows to be a member of the workspace.
  - If there is an SBOM file, but GitHub sent only part of the list of files, evgraph may not have
    seen a lockfile. There is then no match and no disagreement: the answer is "could not tell".
  - Evgraph never reads `yarn.lock`, `pnpm-lock.yaml`, `bun.lock`, `bun.lockb`, `Pipfile.lock`,
    `pdm.lock`, `pylock.toml` or a file such as `pylock.dev.toml`. Beside a lockfile
    that it compares, such a file only counts as another lockfile of the language.
  - Each language that was compared has its own sentence. If the top folder has no lockfile for a
    language, or only ones that evgraph never reads, its components are not compared. If another
    language was compared, the report does not mention them.
  - Another version than in the lockfile is a disagreement only if the repository has one lockfile
    of that language, in all its folders. With more than one, another lockfile may explain it, and
    the answer is "could not tell". So is a component that the lockfile does not have at all.
  - The project itself, the members of its workspace and Go's standard library are left out. The
    report counts components without an exact version, and those that the lockfile does not
    settle, such as a package from a folder.
- **Code owners.** The `CODEOWNERS` file at the release. A pull request may have been approved
  under an earlier version of it.
  - An approval counts if it came before the merge, from a second person who can push. It may count
    if evgraph cannot tell whether it is from a second person, for example because the account no
    longer exists.
  - Only pull requests with an approval that counts, or may count, are compared. One without such an
    approval is left out here; the rule `change-reviewed-by-second-person` reports it.
  - In those that are compared, files that the author owns are left out. Every other changed file
    that has owners needs an approval by one of them.
  - One pull request for which evgraph can tell this is enough for a match, if there is no
    disagreement in another. The report says for how many it could not tell.
  - If the owners of a file include a team or an email address, and no named account among them
    approved, evgraph cannot tell for this file: it does not look up the members of a team, and does
    not link an email address to an account.
  - For a file that a pull request renamed or moved, evgraph sees only the new path. It does not
    look for the owners of the old one.
  - Evgraph reads the first 100 files of a pull request. If `CODEOWNERS` has more than 5,000 lines,
    evgraph compares none of it. If it cannot read a pattern for certain, such as one that begins
    with `!`, it cannot tell who owns the files that this line may decide. The same holds for files
    that it did not compare because the patterns take too long.
- **Packages.** See [PyPI and npm](#pypi-and-npm).

If a document was found by a heading, evgraph compares only the text below that heading. For a
decision record it reads the whole file. In policies, standards and records, text struck through
with `~~` does not count, and neither do comments: HTML comments and lines such as
`[//]: # (...)` in Markdown, and the comments of reStructuredText and AsciiDoc.

**How the answers differ**

| Answer | When | Plain `--gate` |
| --- | --- | --- |
| Match | The record agrees | Passes |
| Disagreement | Private reporting is switched off. A checksum file states another SHA-256 for at least one file. The linked pull requests were not merged before the release. An SBOM names another version than the only lockfile of that language. In at least one pull request with an approval that counts, a changed file that the author does not own has only named accounts as owners, and none of them gave an approval that counts or may count. Provenance on PyPI or npm names another origin, or on npm another commit | Fails |
| "Nothing to compare", or no such document found | There is no such document, file, package or provenance, or it says nothing that evgraph can compare. For code owners also: no pull request with an approval that counts, or may count, changed a file that has owners and that the author does not own | Fails |
| Named tool not recognized | The standard names a tool that evgraph did not recognize in the runs of the released commit. This is no disagreement: a standard that names a tool does not say that it runs on every release | Fails |
| "Could not compare" or "could not tell" | Evgraph did not see everything it needed, or what it saw does not settle the question. For example, GitHub did not show the setting or a pull request, the tool's step failed, a checksum file has only SHA-512 values, the records link to more than 20 numbers, a document that evgraph did not read could be the one that agrees, an SBOM is in XML, evgraph did not read a lockfile that it needed, the owners are teams, or `--package-sites` was not given | Passes; `--gate --strict` fails |

A disagreement does not say which side is right. It is a line in the report, and the task can
still say "Found only", because the document itself was found.

The ids of the seven rules are `security-policy-agrees-with-setting`,
`checksum-file-agrees-with-github`, `coding-standard-tool-ran`,
`security-decision-change-merged`, `sbom-agrees-with-lockfile`,
`code-owner-approved-change` and `package-site-names-repository`. `--ignore` leaves out all
answers of a rule, also a disagreement.

**What evgraph reads for this.** It needs no further permission.

- One request for each checksum file and SBOM file that evgraph reads, which GitHub redirects once,
  and one for each linked number that it looks up. The policy and the standard need no request of
  their own.
- If there is an SBOM file that evgraph can read, at most one request for each of the six
  lockfiles that it can compare, in the top folder. The SBOM files are downloaded only if one of these could be read.
- For code owners, about one request for every 20 pull requests with an approval.
- With `--package-sites`, at most two more requests to GitHub, for `pyproject.toml` and
  `package.json` in the top folder. If evgraph recognizes the package, PyPI gets one request for the
  version and one for each of its files, up to 20, and npm gets up to two.
- GitHub keeps the content of release files on another host,
  `release-assets.githubusercontent.com`. Evgraph contacts it only for the content of checksum
  and SBOM files, only in a report by framework, and never sends it the token. If your network
  allows only some hosts, allow this one too: when evgraph has such a file to read and cannot
  reach the host, there is no report. If GitHub refuses a file, the report is made without
  it.

#### PyPI and npm

```bash
evgraph release v0.0.1 --repo securelayer7/PROMPTPurify --framework ssdf --package-sites
```

With `--package-sites`, or `package_sites=True` in `scan_release()`, evgraph asks PyPI or npm which
repository the provenance of the package names. It needs a framework. This is a part of the report:

```text
  PS.3.2  GitHub lists provenance for 1 of 4 release files (as of today, not at the release).
          The release has a file that is named like an SBOM: SBOM.cdx.json (as of today, not at the
          release).
          265 of 265 npm components in the SBOM have the version in package-lock.json (as of today,
          not at the release).
          npm lists provenance for promptpurify 0.0.1 that names this repository and the released
          commit (as of today, not at the release).
          Recorded by GitHub. Does not show that an SBOM is complete or correct, or that provenance
          on a package site is genuine.
```

**What is sent.** The name and version of the package go to `pypi.org` or `registry.npmjs.org`, also
for a private repository. PyPI also gets the names of the files that it listed itself. No GitHub
token is sent. Without the option, evgraph contacts neither site. The report by the tasks of the
SSDF then says that they were not checked.

**Which package.** Evgraph takes the name from `pyproject.toml` or `package.json` in the top folder:

- `pyproject.toml` must have a `name` in its `[project]` table. Its version must be that of the
  release tag; `1.0` and `1.0.0` count as the same. If the file has no version, evgraph takes the
  one in the tag, but only from a tag such as `v1.2.3` or `NAME-1.2.3`.
- `package.json` must have a name and the version of the release tag, in full, such as `1.2.3`. npm
  leaves out what stands behind a `+` in a version, so evgraph asks without it. If the file and the
  tag both have such a part, the two must be the same. A package that is marked as `private` is left
  out.
- The version must be the whole version in the tag: `1` is not that of `v2.0b1`. If another number
  or a word such as `beta` stands before it, as in `2024-app-1.2.3` or `beta-1.2.3`, evgraph
  recognizes no version. The package's own name does not matter, nor does a number inside a word, as
  in `py3.10-1.2.3`. But a number such as `2.0` in a word counts if a `v` stands right before it, as
  in `libv2.0.0-1.0`, or if other letters join it to the version, as in `foo2.0snapshot1`.
- If both files name a package with this version, evgraph asks both sites. One disagreement is then
  enough for a disagreement.

What to know about the answers:

- **Evgraph checks no signature.** It says what the site lists, not that it is genuine.
- **The name can belong to somebody else.** The file in the top folder is all that evgraph has. If
  your project is not published, a stranger's package can have its name and version, and the report
  then speaks of that package.
- **If the repository was renamed or moved after the package was published, its provenance is a
  disagreement.** It still names the old repository.
- **npm's provenance can also name a commit.** It must then be the released one. For PyPI, evgraph
  compares the repository only.
- **Limits.** Evgraph asks PyPI about at most 20 files of a version. If there are more, a match says
  so, and so does an answer that the site lists no provenance. Evgraph does not read a
  `pyproject.toml` or `package.json` above 512,000 bytes, or an answer of a site above 10 MB.
- **What evgraph cannot read is never "no provenance".** That is so for a file or an answer above
  these sizes, and when one has a form that evgraph does not know. The report says that evgraph
  could not read it or could not tell the package name, unless other provenance of the package
  already shows a disagreement.
- **The answer is that of today**, not of the day of the release.
- **If a site cannot be reached, or answers with an error or a redirect, there is no report.** Run
  evgraph again later, or leave the option out. "Not found" is no such error. If the site does not
  find the version, the report says that it shows none. If it finds no provenance for any file that
  evgraph asked about, the report says so. If only some files on PyPI have provenance, a match says
  for how many.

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
