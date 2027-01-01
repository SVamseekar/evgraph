# evgraph-ssdf

[![License](https://img.shields.io/badge/License-BSD_3--Clause-blue.svg)](https://github.com/SVamseekar/evgraph/blob/main/LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)

**NIST's Secure Software Development Framework (SSDF) 1.1 as a framework pack for [Evgraph](https://github.com/SVamseekar/evgraph).**

## What is it

With this package installed, `evgraph release` reports what it found about a
release by the tasks of
[NIST SP 800-218, SSDF Version 1.1](https://doi.org/10.6028/NIST.SP.800-218).

The package holds data and no code: one file, `ssdf-1.1.json`, in NIST's
OSCAL catalog format. For each of the 42 tasks it gives NIST's own text and a
short title written for evgraph. For the 30 tasks where a repository can show
something, it also gives

- the strongest evidence that a GitHub repository could show,
- what that evidence does not show.

It links evgraph rules to these 30 tasks:

| Task | Rules |
| --- | --- |
| PO.1.2 | `security-requirements-found` |
| PO.2.1 | `code-owner-review-required-by-branch-rule`, `code-owners-file-found`, `code-owner-approved-change` |
| PO.3.1 | `security-check-required-by-branch-rule`, `security-tool-list-found`; related: `security-tool-named-in-workflow` |
| PO.3.2 | `build-tool-update-merged` |
| PO.3.3 | `security-tool-ran-on-release` |
| PO.4.1 | `security-check-required-by-branch-rule`, `security-criteria-found` |
| PO.4.2 | `required-security-check-ran-on-release` |
| PO.5.1 | `environment-has-protection-rules` |
| PS.1.1 | `change-reviewed-by-second-person`, `code-signed-by-person`, `branch-rule-limits-changes`, `tag-rule-limits-changes` |
| PS.2.1 | `attestation-listed-for-release-files`, `release-immutable`, `checksum-file-on-release`, `signature-file-on-release`, `checksum-file-agrees-with-github`, `package-site-names-repository` |
| PS.3.1 | `release-immutable` |
| PS.3.2 | `provenance-or-sbom-attestation-listed`, `sbom-file-on-release`, `sbom-agrees-with-lockfile`, `package-site-names-repository` |
| PW.1.1 | `threat-model-found` |
| PW.1.2 | `security-decision-record-found`, `security-decision-change-merged` |
| PW.2.1 | `design-document-change-reviewed` |
| PW.4.1 | `dependency-update-merged`, `lockfile-found` |
| PW.4.4 | `dependency-scan-ran-on-release`, `dependabot-alerts-handled` |
| PW.5.1 | `secure-coding-standard-found`, `coding-standard-tool-ran`; related: `style-guide-found` |
| PW.6.1 | `exact-build-tool-version-found` |
| PW.6.2 | `compiler-safety-option-found` |
| PW.7.1 | `approval-required-by-branch-rule`, `code-analysis-required-by-branch-rule`, `code-review-rule-found` |
| PW.7.2 | `change-reviewed-by-second-person`, `code-analysis-ran-on-release`; related: `approval-covers-merged-code` |
| PW.8.1 | `security-test-required-by-branch-rule`, `security-test-plan-found`; related: `test-folder-found` |
| PW.8.2 | `security-test-ran-on-release` |
| PW.9.2 | `secure-settings-found` |
| RV.1.1 | `dependabot-alerts-handled`, `private-reporting-enabled` |
| RV.1.2 | `scheduled-security-scan-ran` |
| RV.1.3 | `security-policy-found`, `security-policy-agrees-with-setting` |
| RV.2.1 | `advisory-agrees-with-database`, `advisory-published` |
| RV.2.2 | `fixed-version-released`, `dependabot-alerts-fixed` |

A related rule adds a line to the report and never changes the status of the task.
What each rule expects is in the
[list of rules](https://github.com/SVamseekar/evgraph/blob/main/reference/python/evgraph-rules/README.md).

## What to know before you use it

- **NIST did not make or endorse this pack.** The text of the tasks is NIST's.
  Everything else is evgraph's own reading of it.
- **The mapping was not reviewed by an expert.**
- **6 of the 30 tasks can only say "Found only".** Something was found, such as a
  document or file with such a name, and nothing else confirms it. Its content is not
  judged. RV.2.1 is one of them: evgraph compares advisories with GitHub's reviewed
  database, but that is often filled from the project's own advisory.
- **For 3 of the 30 tasks the strongest answer is "Found and cross-checked"**: PW.1.2,
  PW.5.1 and RV.1.3. There evgraph compares a document with a record that its own text did
  not create. The other 21 can show something that GitHub itself recorded.
- **Three of these 21 also have comparisons**, and can say "Found and cross-checked" when
  GitHub itself recorded nothing for them. PO.2.1 compares `CODEOWNERS` with the
  approvals. PS.2.1 compares checksum files with GitHub's record: a match shows that the
  files are those that GitHub recorded, not who built them. PS.3.2 compares SBOM files
  with the lockfile. With `--package-sites`, PS.2.1 and PS.3.2 also ask PyPI or npm whether
  the provenance of the package names this repository; evgraph checks no signature. The
  [main README](https://github.com/SVamseekar/evgraph#documents-compared-with-records)
  says what each comparison does not show.
- **Only the security tools on evgraph's list are recognized.** That a tool ran and
  finished says nothing about what it found. The
  [main README](https://github.com/SVamseekar/evgraph#known-security-tools) has the list
  and the limits.
- 12 of the 42 tasks, such as security training, cannot be seen in a repository
  at all.
- **Plain `--gate` now also fails when a document or file was not found, when a rule
  about security tools, settings, signatures, advisories or alerts is not met, or when one
  that compares documents, files, code owners or packages with other records is not met**,
  which is so for nearly every release. `--gate --strict` also fails when evgraph could not tell.
  Leave rules out with `--ignore RULE`, or use `--framework none`.
- A report says what evidence was found. It does not say whether a project
  follows the SSDF.

## Where to get it

The package is not published on PyPI yet. From source:

```bash
git clone https://github.com/SVamseekar/evgraph.git
cd evgraph
pip install -e reference/python/evgraph-core
pip install -e reference/python/evgraph-rules
pip install -e reference/python/evgraph
pip install -e reference/python/evgraph-cli
pip install -e reference/python/evgraph-ssdf
```

## Quickstart

Evgraph finds the pack by itself:

```bash
evgraph release v1.2.0 --repo OWNER/REPO
```

With more than one framework installed, choose this one with
`--framework ssdf`, or `--framework ssdf@1.1` for this version. `--framework none`
reports without a framework.

## Dependencies

- `evgraph-cli`, which brings `evgraph`, `evgraph-rules` and `evgraph-core`.

`pytest>=7` and `jsonschema>=4` are required for the test suite
(`pip install -e "reference/python/evgraph-ssdf[test]"`).

## Getting help and contributing

Questions, bug reports and corrections to the mapping are welcome in
[GitHub Issues](https://github.com/SVamseekar/evgraph/issues). See also
[CONTRIBUTING.md](https://github.com/SVamseekar/evgraph/blob/main/CONTRIBUTING.md).

## License

[BSD 3-Clause](https://github.com/SVamseekar/evgraph/blob/main/LICENSE).

The text of the tasks is from NIST SP 800-218. Republished courtesy of the
National Institute of Standards and Technology.
