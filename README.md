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
  and `evgraph-rules`; `mlflow>=2.0` is an optional extra for the MLflow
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
- `--format` also accepts `json`, `markdown`, `sarif` and `oscal`. With a
  framework package installed, add `--framework none` to use them.
- `--gate` returns exit code `1` for unmet expectations, and `--gate --strict`
  also when evgraph could not tell. A release without any changes does not pass
  the gate, and a first release does not pass `--gate --strict`, because there
  is no earlier release to compare it with.
- If you work alone, nobody else can approve your changes, so add
  `--ignore change-reviewed-by-second-person --ignore approval-covers-merged-code`.
  The findings stay in the report. Without `--strict`, the gate lets "could not
  tell" pass. An approval by an account that no longer exists is such a case,
  also when you ignore only `change-reviewed-by-second-person`.

**A report on a private repository contains private information**: usernames,
first lines of commit messages, and check names. Treat it like the
repository itself. Email addresses are never recorded.

### By framework (not yet released)

> The package `evgraph-ssdf` is not on PyPI yet. Install all five packages from
> source to try it.

With `evgraph-ssdf` installed, `evgraph release` reports by the tasks of
[NIST SSDF 1.1](https://doi.org/10.6028/NIST.SP.800-218), a list of 42 tasks
for secure software development:

```bash
evgraph release v0.2.0 --repo SVamseekar/evgraph
```

```text
SVamseekar/evgraph  v0.2.0  published 2026-12-23
Compared with v0.1.3
NIST SSDF 1.1. The mapping was not reviewed by an expert.

Who changed the code, and did someone else look?
  Not visible from here:
  PW.7.2  No second person who can push approved any of 3 changes before merge: #10, #11, #12.
          Evgraph did not look for a code analysis tool.
          Reason: not there; did not look.
  PS.1.1, PW.7.1, PO.2.1  Did not look: evgraph does not check this yet.

Was it scanned and tested for security?
  Not visible from here:
  PO.3.3, PW.4.4, PW.8.2, PO.3.1, PO.4.1, PO.4.2, PW.8.1, PW.5.1  Did not look: evgraph does not
    check this yet.

Can users check what they download?
  Not visible from here:
  PS.2.1, PS.3.1, PS.3.2  Did not look: evgraph does not check this yet.

How was it built, and from what?
  Not visible from here:
  PW.4.1, PO.3.2, PO.5.1, PW.6.1, PW.6.2  Did not look: evgraph does not check this yet.

What happens when someone finds a vulnerability?
  Not visible from here:
  RV.1.3, RV.1.1, RV.1.2, RV.2.1, RV.2.2  Did not look: evgraph does not check this yet.

Are the security decisions written down?
  Not visible from here:
  PW.2.1, PO.1.2, PW.1.1, PW.1.2, PW.9.2  Did not look: evgraph does not check this yet.

Cannot be seen in a repository: 12 tasks
  PO.1.1, PO.1.3, PO.2.2, PO.2.3, PO.5.2, PW.1.3, PW.4.2, PW.9.1, RV.3.1, RV.3.2, RV.3.3, RV.3.4

This reports what evgraph could see. It is not a compliance verdict.
```

A task with evidence shows the strongest that was found, which changes it covers
and what it does not show. "Recorded by GitHub" means that GitHub itself recorded
it, "Found and cross-checked" that something was found and an independent record
agrees with it, and "Found only" that nothing else confirms it. A task without
evidence says why.

- **Most tasks are not checked yet.** Only PW.7.2, code review and code
  analysis, has rules so far, and evgraph does not look for code analysis tools
  yet. 12 of the 42 tasks cannot be seen in a repository at all.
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
`--framework none --format json` lists the findings of every rule except
`code-analysis-ran-on-release`, which speaks only when a framework is used.

**With a framework, `--gate --strict` fails for every release for now.** Evgraph
does not look for code analysis tools yet, so `code-analysis-ran-on-release`
always answers "could not tell". To leave that rule out, add
`--ignore code-analysis-ran-on-release` or use `--framework none`.

#### Permissions in GitHub Actions

```yaml
permissions:
  contents: read
  pull-requests: read
  checks: read
  statuses: read
  actions: read   # optional, asked for only in a report by framework
env:
  GH_TOKEN: ${{ github.token }}
```

These keys belong to the job. On a private repository evgraph stops without the first four. On a
private repository without `actions: read`, the report by framework is still made, and its first
lines name the missing permission. Evgraph does not look for code analysis tools yet, so adding this permission does not
bring more evidence today. If your job needs other permissions, list them too: GitHub sets every
permission that is not listed to `none`.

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
