# evgraph-cli

[![PyPI](https://img.shields.io/pypi/v/evgraph-cli.svg)](https://pypi.org/project/evgraph-cli/)
[![License](https://img.shields.io/badge/License-BSD_3--Clause-blue.svg)](https://github.com/SVamseekar/evgraph/blob/main/LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)

**The `evgraph` command-line tool for [Evgraph](https://github.com/SVamseekar/evgraph).**

## What is it

`evgraph-cli` gives shell scripts, CI pipelines, and pre-commit hooks the
same governance scan the `evgraph` Python API exposes, without writing any
Python. It is intentionally a *thin* wrapper: this package contains no
logic of its own beyond argument parsing and output-format selection —
scanning and reporting are entirely delegated to
`evgraph.scan()` / `evgraph.scan_dataset_manifest()` / `Report`, so the CLI
and the library can never drift in behavior. A missing approval timestamp stays inconclusive. The scan does not invent the field.

## Main features

- **`evgraph scan MODEL_CARD APPROVAL DEPLOYMENT`** — runs the Model Card
  adapter across the three linked artifacts and prints a `Report`.
- **`evgraph scan-dataset-manifest MANIFEST`** — runs the dataset-manifest
  adapter over a CSV file and prints a `Report`.
- **`evgraph release [TAG]`** — *not yet released.* Reports what GitHub recorded
  about one release: changes, reviews and checks. With a framework it also looks
  for documents and files, for [known security
  tools](https://github.com/SVamseekar/evgraph#known-security-tools), for [settings and
  signatures](https://github.com/SVamseekar/evgraph#settings-and-signatures), and for
  [advisories, handled alerts and dependency
  updates](https://github.com/SVamseekar/evgraph#vulnerabilities-and-updates), and
  [compares documents, files, code owners and packages with other
  records](https://github.com/SVamseekar/evgraph#documents-compared-with-records). It
  contacts `api.github.com` and, only with a framework and only for the content of
  checksum and SBOM files, `release-assets.githubusercontent.com`. Other hosts are asked
  only with `--package-sites`. The token goes only to `api.github.com`.
  It needs a GitHub token: `GH_TOKEN`, `GITHUB_TOKEN` or
  `gh auth login`. Any GitHub token works for a public repository. For a private one,
  run evgraph in GitHub Actions with read permissions, or use `gh auth login`,
  which can also write. Fine-grained tokens do not work there, because GitHub does
  not let them read checks. Its default format is `text`.
- **`--framework NAME`** (`release` only) — reports by the tasks of an installed
  framework pack, such as `evgraph-ssdf`. `NAME@VERSION` chooses a version, and
  `none` gives the plain report. Without the option, the installed framework is
  used, if there is one. With several installed, you have to choose. A report by
  framework is text only; use `--framework none` for the other formats.
- **`--package-sites`** (`release` only, with a framework) — also asks PyPI or npm
  whether the provenance of the package names this repository. The package is the one in
  `pyproject.toml` or `package.json` in the top folder. This sends its name and version to
  `pypi.org` or `registry.npmjs.org`, also for a private repository, and never the token.
  Evgraph checks no signature. If a site cannot be reached, the command ends with exit
  code `2`. The [main README](https://github.com/SVamseekar/evgraph#pypi-and-npm) has the
  limits.
- **`--format {json,markdown,sarif,oscal}`** — selects how the report is
  rendered (default `json`); `sarif` for CI annotations, `markdown` for a
  human-readable review, `oscal` for compliance tooling.
- **`--gate`** — after printing the report, return exit code `1` when gate
  evaluation finds evidence expectations not met, or when the scan produced no
  findings at all (nothing was checked, so nothing can pass).
- **`--gate --strict`** — also return exit code `1` when gate evaluation finds
  inconclusive evidence. For `evgraph release` with a framework, plain `--gate` now
  also fails when a document or file was not found, when a rule about security
  tools, settings, signatures, advisories or alerts is not met, or when one that compares
  documents, files, code owners or packages with other records is not met; see below.
- **`--ignore RULE_ID`** (`release` only, with `--gate`) — leaves a rule out of
  the gate decision. Repeat it for more rules.

For `evgraph release`, the gate counts every rule, also ones that a report by
framework does not show. When the gate fails with a framework, up to five reasons
are printed to stderr, each on a line that starts with `evgraph: gate: `.

With a framework, plain `--gate` now also fails when a document or file was not found,
when a rule about security tools, settings, signatures, advisories or alerts is not
met, or when one that compares documents, files, code owners or packages with other
records is not met, which is so for nearly every release. The rules that compare are not
met when the record disagrees, and also when there is nothing to compare. A scan step
that failed and "could not compare" count only with `--gate --strict`. So does
`package-site-names-repository` when `--package-sites` is not given. Leave
rules out with `--ignore RULE`, or use `--framework none`. The ids are in the [list of
rules](https://github.com/SVamseekar/evgraph/blob/main/reference/python/evgraph-rules/README.md).

A release without changes fails `--gate`, and a first release fails
`--gate --strict`. If you work alone, nobody else can approve your changes, so add
`--ignore change-reviewed-by-second-person --ignore approval-covers-merged-code`.
Without `--strict`, the gate lets "could not tell" pass. An approval by an account
that no longer exists is such a case, also when you ignore only
`change-reviewed-by-second-person`.

## Exit codes

By default, completed scans are report-only: findings are printed and the CLI
returns `0`, even when the report contains unmet evidence expectations. Use
`--gate` when a shell script or CI pipeline should trip on those findings, and
`--gate --strict` when inconclusive findings should also trip the gate. For
`evgraph release` with a framework, plain `--gate` now also fails when a document
or file was not found, when a rule about security tools, settings, signatures,
advisories or alerts is not met, or when one that compares documents, files, code owners
or packages with other records is not met, which is so for nearly every release. Leave
rules out with `--ignore RULE`, or use `--framework none`.

- `0` — the command completed and no requested gate tripped.
- `1` — `--gate` was requested and gate evaluation tripped.
- `2` — usage, tool, adapter, or input error, including any unexpected
  failure. Exit `1` only ever means a tripped gate.

`evgraph --version` prints the installed version.

Gate exit codes are automation signals over evidence findings, not legal or
regulatory compliance verdicts.

## Where to get it

The source is hosted on GitHub at: https://github.com/SVamseekar/evgraph

Binary installers for the latest released version are available at the
[Python Package Index (PyPI)](https://pypi.org/project/evgraph-cli/):

```bash
pip install evgraph-cli
```

From source, for contributing:

```bash
git clone https://github.com/SVamseekar/evgraph.git
cd evgraph
pip install -e reference/python/evgraph-core
pip install -e reference/python/evgraph-rules
pip install -e reference/python/evgraph
pip install -e reference/python/evgraph-cli
```

## Dependencies

- [`evgraph`](https://pypi.org/project/evgraph/) — installed automatically
  as a dependency, which in turn pulls in `evgraph-core`, `evgraph-rules` and
  `pyyaml` (not yet released).

`pytest>=7` is required for the test suite
(`pip install "evgraph-cli[test]"`).

## Quickstart

```bash
evgraph scan model_card.json approval.json deployment.json --format markdown
evgraph scan-dataset-manifest dataset_manifest.csv --format json
```

In a CI pipeline, emitting SARIF lets findings show up as inline annotations
in tools that already consume that format:

```bash
evgraph scan model_card.json approval.json deployment.json --format sarif > evgraph.sarif
```

## Documentation

| For | Start here |
| --- | --- |
| The Python API this CLI wraps | [`evgraph`](https://pypi.org/project/evgraph/) package README |
| Output format details (SARIF, OSCAL) | [`docs/specs/`](https://github.com/SVamseekar/evgraph/tree/main/docs/specs) |
| Runnable examples | [`examples/`](https://github.com/SVamseekar/evgraph/tree/main/examples) |
| The full library stack | [Main project README](https://github.com/SVamseekar/evgraph) |

## Getting help

Ask questions and report bugs via
[GitHub Issues](https://github.com/SVamseekar/evgraph/issues) on the main
repository.

## Contributing

All contributions, bug reports, and feature requests are welcome on the main
repository. See
[CONTRIBUTING.md](https://github.com/SVamseekar/evgraph/blob/main/CONTRIBUTING.md)
and the
[Code of Conduct](https://github.com/SVamseekar/evgraph/blob/main/CODE_OF_CONDUCT.md).
Security reports:
[SECURITY.md](https://github.com/SVamseekar/evgraph/blob/main/SECURITY.md).

## License

[BSD 3-Clause](https://github.com/SVamseekar/evgraph/blob/main/LICENSE).
