# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Package versions in this monorepo (`evgraph-core`, `evgraph-rules`, `evgraph`,
`evgraph-cli`, `evgraph-ssdf`) are released together under a shared tag of the
form `vX.Y.Z`.

## [Unreleased]

### Added

- **`evgraph release`** reports what GitHub recorded about one release: what
  changed, how each change came in, who approved it, and whether the checks had
  passed in time. It needs a GitHub token and no configuration. Any GitHub token
  works for a public repository. For a private one, run it in GitHub Actions with
  read permissions, or use `gh auth login`, which can also write. Fine-grained
  tokens do not work there, because GitHub does not let them read checks. Text
  is its default output; JSON, Markdown, SARIF and OSCAL also work.
- **Messages about a token that may not read.** `evgraph release` stops when
  GitHub refuses a read that the report needs. When a fine-grained token can see
  a private repository but may not make such a read, evgraph says that this kind
  of token does not work there and what to use instead. In GitHub Actions, when
  the workflow's token lacks a permission, it names the four read permissions to
  add to the job.
- `scan_release()` for the same in Python, `Report.to_text()`, and the GitHub
  release adapter behind them.
- **Documents and files.** With a framework, `evgraph release` also looks for
  documents and files at the release tag, and for checksum, signature and SBOM
  files on the release.
  - Documents are recognized by English words in the file name or in a heading of
    a Markdown or reStructuredText file. They are searched in the top folder,
    `.github/`, `docs/`, `doc/` and the top folders `adr/`, `adrs/` and
    `decisions/`. Changelogs are left out. The content is not judged, and links in
    a document are not opened.
  - If the repository has no security policy and no `SECURITY` file, evgraph looks
    in the owner's public `.github` repository, as it is today.
  - Lockfiles and files on the release are known by their names. For checksum files these
    are names such as `checksums.txt`, `SHA256SUMS`, `sha256.sum` and `*.sha256sum`, and for
    SBOM files names such as `*.spdx.json`, `*.cdx.json`, `*.bom.json`, `*.sbom`,
    `*-sbom.json` and `sbom-*.json`. From the release, evgraph downloads only checksum and
    SBOM files, to compare them as described below. The report counts code owners
    and does not name them as owners.
  - For a threat model, evgraph looks for the commit that last changed its text and
    for an approval of the pull request behind it.
  - If GitHub sends only part of the list of files, or a link or submodule could
    hide a document, the answer is "could not tell", never "not there".
- **Settings and signatures.** With a framework, `evgraph release` also reports:
  - the rules of the branch that most pull requests of the release were merged into,
    and of the release tag. A rule that GitHub does not show is "could not tell".
  - signatures by a person that GitHub verified. GitHub signs changes made on its
    website itself; these are named, but do not count as signed by a person.
  - whether the release is immutable, and which attestations GitHub lists for its
    files. Evgraph asks about at most 100 files and verifies no attestation. A
    release attestation is not build provenance, and the report says so.
  - whether a deployment environment has protection rules, and whether private
    vulnerability reporting is switched on.

  Settings are those of the day of the report. Who may bypass a rule is not visible.
- **Vulnerabilities and updates.** With a framework, `evgraph release` also reports:
  - the published security advisories of the repository, and whether GitHub's reviewed
    database agrees with them on severity and, where one is named, on a fixed version.
    The database is asked by package, and its record is often made from the project's
    own advisory. No published advisory does not mean that there were no
    vulnerabilities.
  - whether a release has the number of a fixed version that an advisory names. Only
    numbers of two or more parts are compared, and `1.2` is the same as `1.2.0`. A
    number behind `<`, `<=`, `≤` or `>` does not count as a fixed version.
  - how many Dependabot alerts were fixed or dismissed, and the date of the last one.
    Open alerts are never asked for, recorded or shown. When evgraph could read the
    handled alerts, the report says that it does not show open ones. It says so whether
    or not there are any.
  - merged pull requests of the release in which Dependabot or Renovate updated
    components, workflows or actions. Evgraph knows the bots by their usual accounts
    and the updates by common file names. Other updates are not recognized.

  Advisories and alerts are those of the day of the report.
- **Known security tools.** With a framework, `evgraph release` also reports which
  security tools of a fixed list ran on the released commit, which ran on a schedule, and
  which the rules of the branch require. The
  [README](README.md#known-security-tools) has the list, of 2026-12-26, and the limits.
  - A tool is recognized by its command or action in a workflow file at the released
    commit, and by the same step in GitHub's record of the run, never by the name of a
    job. A tool that is not on the list is not recognized.
  - "Ran and finished" says nothing about what the tool found. If the step failed, if
    the file can hide a failure, or if the run may have looked at other code, the answer
    is "could not tell". The same holds for a job that does not check out the repository,
    and for scans of a container image, a website or a remote repository, such as those of
    ZAP and `trivy image`.
  - Scheduled scans and required checks are those of the day of the report. Evgraph asks
    only for scheduled runs of the workflow files that are there at the release.
  - A report needs a few more requests. In seven releases tried, it was 1 to 14
    requests out of 40 to 406 in all.
- **Documents compared with records.** With a framework, `evgraph release` also makes seven
  comparisons of a document, a file or a package with another record. The
  [README](README.md#documents-compared-with-records) says what each comparison shows and
  what its limits are.
  - A security policy that asks for reports through GitHub's private reporting, with
    GitHub's setting of today. A policy that asks for a report by another way only, such
    as an advisory sent by email, does not count.
  - The SHA-256 values in the checksum files on the release, with those that GitHub
    recorded. A match shows that the files are those that GitHub recorded, not who built
    them.
  - The code analysis tools that a secure coding standard names, with the workflow runs
    of the released commit.
  - The pull requests that a security decision record links to, with whether they were
    merged before the release.
  - The components in the SBOM files on the release, with the versions in the lockfile in
    the top folder. Evgraph reads CycloneDX, SPDX 2 and Syft in JSON, and `go.mod`,
    `package-lock.json`, `npm-shrinkwrap.json`, `Cargo.lock`, `uv.lock` and `poetry.lock`.
    Another version is a disagreement only if the repository has one lockfile of that
    language. If one of these lockfiles in the top folder was not read, and the SBOM has
    components of its language, there is no match. There is none either if GitHub sent
    only part of the list of files. A match does not show that the SBOM is complete.
  - The owners in the `CODEOWNERS` file of the release, with the approvals of the pull
    requests that changed their files. Pull requests without an approval that counts, or
    may count, are left out. If the owner is a team or an email address, the answer is
    mostly "could not tell".
  - The provenance that PyPI or npm lists for the package of the release, with this
    repository and, for npm, the released commit. Only with the option `--package-sites`.
    Evgraph checks no signature.

  The report tells a disagreement, "nothing to compare" and "could not compare" apart.
- **`--package-sites`** for `evgraph release`, and `package_sites=True` for
  `scan_release()`, ask PyPI and npm about the package that `pyproject.toml` or
  `package.json` in the top folder names. This sends the name and version of the package
  there, also for a private repository. The option needs a framework. If a site cannot be
  reached, there is no report.
- **Other hosts.** For the content of checksum and SBOM files, evgraph contacts
  `release-assets.githubusercontent.com`, where GitHub keeps release files. It does so
  only with a framework. With `--package-sites` it also contacts `pypi.org` and
  `registry.npmjs.org`. The token goes only to `api.github.com`.
- **`evgraph` now depends on `pyyaml>=6.0`**, to read workflow files.
- 60 rules about a release. Six are about its history, changes and checks:
  `release-history-continuous`, `change-has-pull-request`,
  `change-reviewed-by-second-person`, `approval-covers-merged-code`,
  `checks-passed-before-merge` and `release-checks-passed`. They say nothing about
  other kinds of evidence, so existing scans give the same findings.
- 11 more are about security tools and tests, and speak only in a report by
  framework:
  - 4 about the released commit: `code-analysis-ran-on-release`,
    `dependency-scan-ran-on-release`, `security-test-ran-on-release` and
    `security-tool-ran-on-release`.
  - 4 about the rules of the branch: `security-check-required-by-branch-rule`,
    `code-analysis-required-by-branch-rule`, `security-test-required-by-branch-rule`
    and `required-security-check-ran-on-release`.
  - `scheduled-security-scan-ran`, `security-tool-named-in-workflow` and
    `test-folder-found`.
- 19 more are about documents and files, and also speak only in a report by
  framework:
  - 11 about documents: `security-policy-found`, `threat-model-found`,
    `security-requirements-found`, `security-decision-record-found`,
    `secure-coding-standard-found`, `code-review-rule-found`,
    `security-test-plan-found`, `security-tool-list-found`,
    `security-criteria-found`, `secure-settings-found` and `style-guide-found`.
  - 4 about files of the project: `code-owners-file-found`, `lockfile-found`,
    `exact-build-tool-version-found` and `compiler-safety-option-found`.
  - 3 about files on the release: `checksum-file-on-release`,
    `signature-file-on-release` and `sbom-file-on-release`.
  - `design-document-change-reviewed`, about the change that gave a threat model
    its released text.
- 10 more are about settings and signatures, and also speak only in a report by
  framework: `approval-required-by-branch-rule`,
  `code-owner-review-required-by-branch-rule`, `branch-rule-limits-changes`,
  `tag-rule-limits-changes`, `environment-has-protection-rules`,
  `private-reporting-enabled`, `code-signed-by-person`, `release-immutable`,
  `attestation-listed-for-release-files` and
  `provenance-or-sbom-attestation-listed`.
- 7 more are about advisories, handled alerts and updates, and also speak only in
  a report by framework: `advisory-published`, `advisory-agrees-with-database`,
  `fixed-version-released`, `dependabot-alerts-handled`, `dependabot-alerts-fixed`,
  `dependency-update-merged` and `build-tool-update-merged`.
- The last 7 compare a document, a file or a package with another record, and also speak
  only in a report by framework: `security-policy-agrees-with-setting`,
  `checksum-file-agrees-with-github`, `coding-standard-tool-ran`,
  `security-decision-change-merged`, `sbom-agrees-with-lockfile`,
  `code-owner-approved-change` and `package-site-names-repository`.
- **With a framework, plain `--gate` now also fails when a document or file was not
  found, when a rule about security tools, settings, signatures, advisories or
  alerts is not met, or when one that compares documents, files, code owners or packages
  with other records is not met**, which is so for nearly every release. Leave rules out with
  `--ignore RULE`, or use `--framework none`. Each of the 11 rules about security tools
  and tests is not met when its answer is "not there", for example when evgraph
  recognized no tool of its list. A scan step that failed is "could not tell", which
  only `--gate --strict` counts. The rules about advisories and alerts are:
  - `advisory-published`, `advisory-agrees-with-database` and
    `fixed-version-released`. All three are not met for a project without a published
    advisory. The second is also not met when the database does not match an advisory,
    or when GitHub showed the database but no advisory could be compared with it. The
    third can also be not met when no release has the number of a fixed version.
  - `dependabot-alerts-handled` and `dependabot-alerts-fixed`, when GitHub shows the
    handled alerts and there is none of that kind.

  The two rules about updates never fail plain `--gate`. If evgraph recognizes no
  update, they answer "could not tell".

  Each of the seven rules that compare is not met when the record disagrees, and also when
  there is nothing to compare. "Could not compare" fails only `--gate --strict`. Without
  `--package-sites`, `package-site-names-repository` is such a case.
- **The first six rules always answer for a release**, so silence never hides
  missing evidence. Two effects on the gate:
  - A release without any changes fails `--gate`. The four rules about changes
    (`change-has-pull-request`, `change-reviewed-by-second-person`,
    `approval-covers-merged-code` and `checks-passed-before-merge`) are "not
    met" for it.
  - A first release fails `--gate --strict`, because
    `release-history-continuous` has no earlier release to compare with. With a
    framework, plain `--gate` also fails when a document or file was not found, or
    a rule about security tools, settings, signatures, advisories or alerts, or one that
    compares documents, files, code owners or packages with other records, is not met, as
    described above.
- **`evgraph-ssdf`**, a fifth package: NIST SSDF 1.1 as a framework pack. It
  holds data only. With it installed, `evgraph release` reports by the 42 tasks
  of the SSDF. Rules are linked to 30 tasks. For 21 of these the report can show
  something that GitHub itself recorded, and for PW.1.2, PW.5.1 and RV.1.3 that a
  document agrees with a record. PO.2.1, PS.2.1 and PS.3.2 are three of the 21, and also
  have such comparisons. The other 6 can only say "Found only". One of them is
  RV.2.1: GitHub's reviewed database is often filled from the project's own advisory, so
  that the two agree is no independent confirmation. For the
  last 12 tasks the report says that they cannot be seen in a repository.
  For PW.7.2 the report also shows approvals that do not cover the last commit
  of a pull request, as a related line that does not change the status. NIST did
  not make or endorse the pack.
- **A report by framework goes on without `actions: read` and
  `attestations: read`.** On a private repository, GitHub needs the first to show the
  workflow runs of the released commit and the deployment environments, and the
  second to show attestations. If GitHub refuses, the report is still made. When
  GitHub says that the token lacks a permission, the first lines of the report name
  it. The report also goes on without the optional `vulnerability-alerts: read`,
  which GitHub needs to show Dependabot alerts. The tasks about alerts then name it,
  not the first lines.
- **`--framework NAME`**, `NAME@VERSION` or `none` for `evgraph release`, and
  `framework=` for `scan_release()`. Without it, evgraph uses the installed
  framework, if there is one. A report by framework is text only. `--gate` counts
  every rule, also ones that this report does not show. When it fails on such a
  report, evgraph prints up to five reasons to stderr.
- **Framework packs** from any package: data files in OSCAL's catalog format,
  registered under the entry point group `evgraph.packs`. `load_framework()`
  finds and checks one. See `docs/specs/PES-v0.1.md`.
- **Evidence strength.** A rule may say how the evidence it reads is known:
  recorded by the platform, found and cross-checked, or found only
  (`EvidenceStrength` and `rule_strength` in `evgraph-core`). It is separate from
  the evidence level.
- **Reasons.** A finding may say why it lacks evidence: `NOT_THERE`,
  `NOT_ALLOWED_TO_LOOK`, `DID_NOT_LOOK` or `MAY_BE_DELETED` (`Reason` in
  `evgraph-core`). JSON output has the field `reason` when there is one.
- `--ignore RULE_ID` for `evgraph release --gate`, and `ignore=` for
  `evaluate_gate`, leave a rule out of the gate decision. The finding stays in
  the report. An unknown rule id is an error on the command line.

### Changed

- `res_version` is `0.2` in the JSON output of every command, also of `scan`,
  `scan-dataset-manifest` and `scan-promotion`, whose findings are otherwise the
  same as before. The specification is now `docs/specs/RES-v0.2.md`. Rules
  written for 0.1 still work.

### Deprecated

- Python 3.10. It still works, but a later release will drop it.

## [0.2.0] - 2026-12-23

### Changed

- **The gate fails closed.** `evaluate_gate` (and `--gate`) now fails when a
  scan produced no findings, for example an empty dataset manifest or a
  missing rule pack; it used to pass. `scan()` raises `NoRulesDiscoveredError`
  when no rule is registered under `evgraph.rules`.
- **Approvals must be approvals.** `approval-precedes-deployment` reports
  `EXPECTATION_NOT_MET` when the approval's `decision` or `status` is not an
  approval (rejected, pending, revoked, ...), or when the approval or
  deployment names a different model than the deployed Model Card. It reports
  `INCONCLUSIVE` when the approval names no approver or states a decision it
  cannot read. The Model Card adapter preserves `decision`, `status` and
  `model_name` (assumptions MC-003, MC-004). Findings of this rule now also
  cite the deployed Model Card.
- **Promotion scans judge the promoted version only.** `scan_promotion` with
  MLflow maps only `--model-version`; a version missing from the registry is
  an `AdapterError` (exit `2`). `MLflowModelSource` gains an optional
  `version`.
- **Reproducible output.** Finding ids derive from the rule and cited nodes
  (`evgraph_core.stable_finding_id`), and OSCAL UUIDs from the graph id.
- **Adapter versions.** The Model Card, dataset manifest and MLflow adapters
  report version `0.2.0` in the graph's adapter manifest, since their output
  changed.
- **Exact internal pins.** Each package depends on the other evgraph packages
  at exactly its own version, and `scripts/check_release_version.py` enforces
  it.

### Fixed

- OSCAL Assessment Results now validate against the NIST OSCAL 1.1.2 schema:
  added `import-ap`, `reviewed-controls` and `finding.target`, subjects
  reference back-matter resources, and empty arrays are omitted.
- SARIF results carry locations (the cited source files, or logical locations
  for nodes without a file) and the driver reports its version.
- SARIF `informationUri` and the OSCAL prop namespace point at
  `github.com/SVamseekar/evgraph` instead of the nonexistent `evgraph-org`.
- `dataset-manifest-complete` no longer accepts a whitespace-only license.
- The dataset manifest adapter rejects duplicate `dataset_id`s with an
  `AdapterError`, reads UTF-8 with or without a byte order mark, and keeps a
  short row's missing cells empty instead of crashing.
- The CLI reports unreadable paths (for example a directory), non-UTF-8 files
  and JSON that is not an object as exit `2` errors instead of tracebacks; any
  unexpected failure also exits `2`, so exit `1` always means a failed gate.

### Added

- `evgraph --version`.

## [0.1.3] - 2026-10-04

### Fixed

- `approval-precedes-deployment` reports INCONCLUSIVE when `approved_at` or
  `deployed_at` is not a valid ISO-8601 timestamp, instead of aborting the
  whole scan with `Invalid isoformat string`.

### Changed

- Package descriptions describe evgraph itself; downstream product names were
  removed from PyPI metadata.

## [0.1.2] - 2026-08-25

### Added

- GitHub Actions publish workflow using PyPI Trusted Publishing (OIDC).
  Production uploads are triggered by `v*` tags; TestPyPI uploads are
  triggered by workflow dispatch. No production PyPI token is stored in the
  repository. Each package uses its own GitHub environment (`pypi-evgraph`,
  `pypi-evgraph-core`, …). See [`docs/publishing.md`](docs/publishing.md).
- CI now also checks lockstep package versions, builds wheels/sdists, and
  runs `twine check --strict`.
- Maintainer scripts: `scripts/build_dists.py`, `scripts/check_release_version.py`.
- Dependabot for GitHub Actions.
- Opt-in promotion gate: `evaluate_gate` / `GateResult`, `scan_promotion`
  (JSON-only or MLflow+JSON), graph compose with PROM-001 identity links.
- CLI `--gate` / `--strict`, `evgraph scan-promotion`, and reviewer-pack
  example under `examples/promotion_gate/`.

## [0.1.1] - 2026-08-17

Documentation-only release. No code changes.

### Changed

- Rewrote the root README and all four package READMEs
  (`evgraph-core`, `evgraph-rules`, `evgraph`, `evgraph-cli`) with
  PyPI/pandas-style structure: "What is it", "Main features", "Where to get
  it", "Dependencies", "Documentation", "Getting help", and "Contributing"
  sections, plus per-package PyPI version badges.
- `pip install` is now the primary install path in every README; the
  editable/source install is kept as a "for contributing" fallback.

## [0.1.0] - 2026-07-28

Initial public release of the Evgraph library stack and specifications.
Published to PyPI on 2026-08-17: [`evgraph-core`](https://pypi.org/project/evgraph-core/),
[`evgraph-rules`](https://pypi.org/project/evgraph-rules/),
[`evgraph`](https://pypi.org/project/evgraph/),
[`evgraph-cli`](https://pypi.org/project/evgraph-cli/).

### Added

#### Specifications

- Evidence Graph Specification (EGS) v0.1
- Rule Evaluation Specification (RES) v0.1
- Adapter Protocol Specification (APS) v0.1
- Reporting Specification (RPS) v0.1
- Plugin Extension Specification (PES) v0.1
- Cross-Vocabulary Specification (CVS) v0.1

#### Packages

- **`evgraph-core` 0.1.0** — foundational types: `EvidenceGraph`,
  `EvidenceNode`, `EvidenceEdge`, `EvidenceLevel`, `Rule`, `Finding`,
  `Adapter`, `AdapterError`, `Assumption`, graph serialization
- **`evgraph-rules` 0.1.0** — built-in rule pack
  (`approval-precedes-deployment`, `dataset-manifest-complete`,
  `model-version-has-training-provenance`), registered via the
  `evgraph.rules` entry-point group
- **`evgraph` 0.1.0** — adapters (Model Card / JSON, dataset-manifest / CSV,
  MLflow model registry), reporters (JSON, Markdown, SARIF, OSCAL), public
  `scan()` / `scan_dataset_manifest()` API, and `discover_rules()`
- **`evgraph-cli` 0.1.0** — `evgraph scan` and `evgraph scan-dataset-manifest`
  command-line entry points

#### Documentation and examples

- Architecture constitution and ADR decision log (`docs/ARCHITECTURE.md`)
- Capability-staged roadmap (`docs/ROADMAP.md`)
- Research notes on standards comparison, practitioner/market check, OSCAL
  round-trip, and MLflow adapter validation (`docs/research/`)
- Runnable examples under `examples/`

[Unreleased]: https://github.com/SVamseekar/evgraph/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/SVamseekar/evgraph/releases/tag/v0.2.0
[0.1.3]: https://github.com/SVamseekar/evgraph/releases/tag/v0.1.3
[0.1.2]: https://github.com/SVamseekar/evgraph/releases/tag/v0.1.2
[0.1.1]: https://pypi.org/project/evgraph/0.1.1/
[0.1.0]: https://github.com/SVamseekar/evgraph/releases/tag/v0.1.0
