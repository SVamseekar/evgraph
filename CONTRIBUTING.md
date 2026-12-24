# Contributing to Evgraph

Thank you for contributing to Evgraph. This guide covers environment setup,
tests, and how we review changes.

## Code of conduct

Participation is governed by our [Code of Conduct](CODE_OF_CONDUCT.md).

## Development setup

Requirements:

- Python 3.10 or newer
- A virtual environment (recommended)

```bash
git clone https://github.com/SVamseekar/evgraph.git
cd evgraph
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

pip install -e reference/python/evgraph-core
pip install -e reference/python/evgraph-rules
pip install -e reference/python/evgraph
pip install -e reference/python/evgraph-cli
pip install -e "reference/python/evgraph-ssdf[test]"
pip install pytest
```

Optional dependencies used by specific adapters or validation:

```bash
pip install mlflow   # only needed for MLflow adapter tests / local demos
```

## Running tests

Each package is independently installable. Run tests from the package directory
so imports resolve correctly:

```bash
cd reference/python/evgraph-core && pytest -q
cd reference/python/evgraph-rules && pytest -q
cd reference/python/evgraph && pytest -q
cd reference/python/evgraph-cli && pytest -q
cd reference/python/evgraph-ssdf && pytest -q
```

Or from the repository root after editable installs, one package at a time. The
test setup of one package affects the others when they share a run:

```bash
pytest reference/python/evgraph-core -q
pytest reference/python/evgraph-rules -q
pytest reference/python/evgraph -q
pytest reference/python/evgraph-cli -q
pytest reference/python/evgraph-ssdf -q
```

## Project layout and dependency rule

Dependencies flow in one direction only (see `docs/ARCHITECTURE.md`):

```
CLI · Python API · Rule packs · Reporters
        ↓
   Adapter Protocol / Rule Evaluation
        ↓
   Evidence Graph (evgraph-core)
```

`evgraph-core` must not import higher-layer packages. Prefer new adapters,
rule packs, and reporters as separate packages or plugins rather than
expanding the core.

## What to contribute

Useful contributions include:

- Adapters for additional artifact formats
- Rules and rule packs (via the `evgraph.rules` entry-point group)
- Framework packs: data files that link the tasks of a framework to rules (via
  the `evgraph.packs` entry-point group; see `docs/specs/PES-v0.1.md`)
- Corrections to the mapping in `evgraph-ssdf`
- Reporters for additional output formats
- Bug fixes and test coverage
- Clarifications to specifications grounded in implementation experience

Out of scope (see architecture non-goals):

- Compliance verdicts or legal determination engines
- Hosted SaaS dashboards or workflow products
- Changes that raise evidence levels beyond what adapters declare

## Pull request checklist

1. Tests pass for every package you touch.
2. New public behavior is covered by tests.
3. Spec or architecture changes are justified by a concrete need in the
   reference implementation (grounding discipline).
4. Commit messages describe *why* the change exists, in complete sentences.
5. No secrets, credentials, or local-only paths are committed.

## Versioning and releases

Packages share a monorepo version tag (`vX.Y.Z`) and follow
[Semantic Versioning](https://semver.org/). User-facing changes go in
`CHANGELOG.md`. Maintainers publish via Trusted Publishing — see
[`docs/publishing.md`](docs/publishing.md).

## Reporting security issues

See [SECURITY.md](SECURITY.md). Do not open public issues for vulnerabilities.
