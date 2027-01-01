# evgraph-rules

[![PyPI](https://img.shields.io/pypi/v/evgraph-rules.svg)](https://pypi.org/project/evgraph-rules/)
[![License](https://img.shields.io/badge/License-BSD_3--Clause-blue.svg)](https://github.com/SVamseekar/evgraph/blob/main/LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)

**The built-in rule pack for [Evgraph](https://github.com/SVamseekar/evgraph).**

## What is it

`evgraph-rules` is the reference implementation of Evgraph's rule-pack
mechanism, and the set of governance checks that ship out of the box.
Rules are deliberately shipped as their *own* package, separate from
`evgraph-core`: policy — what counts as good evidence — should be free to
evolve, gain new checks, or be replaced by an organization's own rule pack,
without ever touching the stable graph and evidence-level vocabulary that
`evgraph-core` defines. A rule pack participates in Evgraph purely by being
`pip install`-ed; `evgraph.discover_rules()` finds every rule registered
under the `evgraph.rules` entry-point group at runtime; `evgraph-rules` is
simply the first (and currently only first-party) example of that
mechanism, not a privileged one.

Each rule here is a small, pure function over an `EvidenceGraph`: it takes a
graph, cites the specific nodes and edges its conclusion rests on, and
returns `Finding`s whose certainty (`EvidenceLevel`) is never higher than the
evidence it cites — enforced by `evgraph_core.compute_finding_level()`, not
by convention.

## Main features

- **`approval-precedes-deployment`** — checks that a deployment's
  `REQUIRES_APPROVAL` edge points to a `HumanApproval` whose `approved_at`
  precedes the deployment's `deployed_at`. Reasoning class `CONSISTENCY`: it
  cross-references two structural timestamps rather than reading either in
  isolation. A missing `approved_at` stays inconclusive. The rule does not invent the timestamp.
  The approval must actually be one: a `decision` or `status` that is not an
  approval (rejected, pending, ...) or a `model_name` that differs from the
  deployed model is "expectation not met"; a record with no approver or an
  unreadable decision is inconclusive. Finding ids are derived from the rule
  and cited nodes, so the same graph always gives the same findings.
- **`dataset-manifest-complete`** — checks that every `Dataset` node in the
  graph declares a non-empty `license` attribute. Reasoning class
  `STRUCTURAL`: a direct presence check on a single node, with no
  cross-referencing between nodes.
- **`model-version-has-training-provenance`** — checks that every node whose
  type ends in `ModelVersion` has a `TRAINED_BY` edge to the run that
  produced it. Deliberately written against the *graph shape*
  (`…ModelVersion` node, `TRAINED_BY` edge) rather than against MLflow by
  name, entirely independent of any one adapter's implementation — so it
  applies unmodified to any future adapter (a different model registry, for
  example) that produces the same shape.
- **60 rules about a GitHub release** — *not yet released.* They read the graph
  of `evgraph release` and stay silent about everything else. Six are about its
  history, changes and checks:

  | Rule | What it expects |
  | --- | --- |
  | `release-history-continuous` | The previous release is part of this one's history |
  | `change-has-pull-request` | Every change came through a merged pull request |
  | `change-reviewed-by-second-person` | A second person who can push approved each change before the merge |
  | `approval-covers-merged-code` | Such an approval is on the pull request's last commit |
  | `checks-passed-before-merge` | Every check that finished before the merge had passed by then |
  | `release-checks-passed` | Every check on the released commit that finished before the release had passed by then |

  11 more are about security tools and tests, and answer only when a framework is
  used. The [main README](https://github.com/SVamseekar/evgraph#known-security-tools)
  has the list of known tools and says how evgraph recognizes them.

  | Rule | What it expects |
  | --- | --- |
  | `code-analysis-ran-on-release` | A known code analysis tool ran and finished on the released commit |
  | `dependency-scan-ran-on-release` | A known dependency scanner ran and finished on the released commit |
  | `security-test-ran-on-release` | A known tool for fuzzing or dynamic testing ran and finished on the released commit |
  | `security-tool-ran-on-release` | A known security tool of any kind ran and finished on the released commit |
  | `scheduled-security-scan-ran` | A scheduled run of a known security tool finished |
  | `security-check-required-by-branch-rule` | A rule of the branch requires a check that runs a known security tool, or the results of one |
  | `code-analysis-required-by-branch-rule` | The same for a known code analysis tool |
  | `security-test-required-by-branch-rule` | The same for a known tool for fuzzing or dynamic testing |
  | `required-security-check-ran-on-release` | A security tool that the rules of the branch require today ran and finished on the released commit |
  | `security-tool-named-in-workflow` | A workflow file at the release names a known security tool |
  | `test-folder-found` | The top folder has a folder with a usual name for tests |

  "Finished" says nothing about what a tool found. When a step failed or evgraph could
  not tell what a run did, the finding is inconclusive.

  19 more are about documents and files, and answer only when a framework is
  used. The [main README](https://github.com/SVamseekar/evgraph#documents-and-files)
  says where evgraph looks and which names it knows.

  | Rule | What it expects |
  | --- | --- |
  | `security-policy-found` | A security policy, in the repository or in the owner's public `.github` repository |
  | `threat-model-found` | A threat model |
  | `security-requirements-found` | Security requirements |
  | `security-decision-record-found` | A decision record with a heading about security |
  | `secure-coding-standard-found` | A secure coding standard |
  | `code-review-rule-found` | A code review rule |
  | `security-test-plan-found` | A security test plan |
  | `security-tool-list-found` | A list of security tools |
  | `security-criteria-found` | Security criteria |
  | `secure-settings-found` | A description of secure settings |
  | `style-guide-found` | A style guide |
  | `code-owners-file-found` | A `CODEOWNERS` file that names at least one owner |
  | `lockfile-found` | A lockfile in the top folder, known by its name only |
  | `exact-build-tool-version-found` | A version file in the top folder that names an exact version of a tool |
  | `compiler-safety-option-found` | A build file in the top folder that names a safety option of a C or C++ compiler |
  | `checksum-file-on-release` | A file on the release that is named like a checksum file |
  | `signature-file-on-release` | A file on the release that is named like a signature |
  | `sbom-file-on-release` | A file on the release that is named like an SBOM |
  | `design-document-change-reviewed` | A second person who can push approved the pull request that a threat model got its released text from |

  A document counts by its name or a heading. Its content is not judged. "Not
  there" is said only when nothing stood in the way of seeing the file; otherwise
  the finding is inconclusive.

  Ten more are about settings and signatures, and also answer only when a
  framework is used. The
  [main README](https://github.com/SVamseekar/evgraph#settings-and-signatures) says
  what to know about their answers.

  | Rule | What it expects |
  | --- | --- |
  | `approval-required-by-branch-rule` | A rule of the branch asks for an approval before a merge |
  | `code-owner-review-required-by-branch-rule` | A rule of the branch asks for a review by a code owner |
  | `branch-rule-limits-changes` | Rules of the branch ask for an approval, a pull request or a review by a code owner, or block a force push or deletion |
  | `tag-rule-limits-changes` | Rules of the release tag block its update, its deletion or a force push |
  | `environment-has-protection-rules` | A deployment environment has required reviewers, a wait timer or a limit on branches or tags |
  | `private-reporting-enabled` | Private vulnerability reporting is switched on |
  | `code-signed-by-person` | GitHub verified a signature by a person on a commit of the release, or the signature of its tag |
  | `release-immutable` | GitHub marks the release as immutable |
  | `attestation-listed-for-release-files` | GitHub lists an attestation, of any type, for at least one file on the release |
  | `provenance-or-sbom-attestation-listed` | GitHub lists a provenance or SBOM attestation for at least one file on the release |

  Seven more are about advisories, handled alerts and dependency updates, and
  also answer only when a framework is used. The
  [main README](https://github.com/SVamseekar/evgraph#vulnerabilities-and-updates)
  says what to know about their answers.

  | Rule | What it expects |
  | --- | --- |
  | `advisory-published` | The repository has a published security advisory with a severity |
  | `advisory-agrees-with-database` | GitHub's reviewed database has the same severity as a published advisory and, where one is named, a fixed version in common. A second finding names the advisories that it does not match |
  | `fixed-version-released` | A release on GitHub has the number of a fixed version that a published advisory names |
  | `dependabot-alerts-handled` | GitHub records at least one Dependabot alert as fixed or dismissed |
  | `dependabot-alerts-fixed` | GitHub records at least one Dependabot alert as fixed |
  | `dependency-update-merged` | A merged pull request of the release by Dependabot or Renovate changed a file that names components |
  | `build-tool-update-merged` | A merged pull request of the release by Dependabot or Renovate changed a workflow or an action |

  The rules about alerts never say whether there are open ones. If evgraph recognizes
  no update, the two rules about updates are inconclusive, never "not met".

  The last seven compare a document, a file or a package with another record, and also
  answer only when a framework is used. The
  [main README](https://github.com/SVamseekar/evgraph#documents-compared-with-records)
  says what they recognize and what a match does not show.

  | Rule | What it expects |
  | --- | --- |
  | `security-policy-agrees-with-setting` | A security policy asks for reports through GitHub's private reporting, and that is switched on |
  | `checksum-file-agrees-with-github` | The checksum files on the release state the SHA-256 that GitHub recorded for at least one other file, and no other value for any |
  | `coding-standard-tool-ran` | A code analysis tool that a secure coding standard names ran and finished on the released commit |
  | `security-decision-change-merged` | A security decision record links to a pull request of this repository that was merged before the release and changed more than such records |
  | `sbom-agrees-with-lockfile` | The components in the SBOM files on the release have a version that the lockfile in the top folder has |
  | `code-owner-approved-change` | In a pull request with an approval that counts, or may count, each changed file with owners has an approval by a person whom `CODEOWNERS` names for it. Files that the author owns are left out, and so are pull requests without such an approval |
  | `package-site-names-repository` | PyPI or npm lists provenance for the package of the release that names this repository and no other origin, and on npm no other commit |

  These rules are "not met" when the record disagrees, and also when there is nothing to
  compare. When evgraph did not see all it needed, the finding is inconclusive. That is so
  for `package-site-names-repository` unless the scan was asked to read PyPI and npm, with
  `--package-sites` or `package_sites=True`. It checks no signature. It is also so for
  `sbom-agrees-with-lockfile`, even if a lockfile agrees, when evgraph compared components but
  GitHub sent only part of the list of files. It is so, too, when no component disagrees but
  evgraph did not read another lockfile in the top folder that it could have compared with
  components in the SBOM.

  The first six rules always answer for a release. When evidence is missing, the
  finding has a `reason`, such as `NOT_THERE` for a release without changes or
  `MAY_BE_DELETED` when GitHub shows no checks. When the evidence is there but
  unclear, the finding is inconclusive and has no reason, for example when the
  only approval is by an account that no longer exists.
- **Evidence strength** — *not yet released.* The release rules declare an
  `evidence_strength`. The six rules in the first table, nine of those about security
  tools, the ten about settings and signatures, `design-document-change-reviewed`, `fixed-version-released` and the
  four about alerts and updates have `EvidenceStrength.RECORDED_BY_PLATFORM`: they
  read what GitHub itself recorded. The seven rules in the last table
  have `EvidenceStrength.CROSS_CHECKED`. The other 22, among them
  `security-tool-named-in-workflow` and `test-folder-found`, have
  `EvidenceStrength.FOUND_ONLY`: nothing else confirms what they found.
  `advisory-agrees-with-database` is one of these, although it compares two records:
  GitHub's reviewed database is often filled from the project's own advisory. The field
  is optional, but only a rule that has it can be linked from a framework pack.
  Such a rule should return one finding per change, because reports by framework
  count findings.
- **Entry-point registration** — all of these rules register under
  `evgraph.rules` in this package's `pyproject.toml`. Installing a
  third-party rule pack the same way makes `scan()` pick it up automatically;
  no changes to `evgraph-core` or `evgraph` are required.

## Where to get it

The source is hosted on GitHub at: https://github.com/SVamseekar/evgraph

Binary installers for the latest released version are available at the
[Python Package Index (PyPI)](https://pypi.org/project/evgraph-rules/):

```bash
pip install evgraph-rules
```

From source, for contributing:

```bash
git clone https://github.com/SVamseekar/evgraph.git
cd evgraph
pip install -e reference/python/evgraph-core
pip install -e reference/python/evgraph-rules
```

## Dependencies

- [`evgraph-core`](https://pypi.org/project/evgraph-core/) — installed
  automatically as a dependency.

`pytest>=7` is required for the test suite
(`pip install "evgraph-rules[test]"`).

## Documentation

| For | Start here |
| --- | --- |
| Rule Evaluation Specification (RES) | [`docs/specs/`](https://github.com/SVamseekar/evgraph/tree/main/docs/specs) |
| How rules plug into `scan()` | [`evgraph`](https://pypi.org/project/evgraph/) package README |
| Writing a third-party rule pack | [`docs/specs/`](https://github.com/SVamseekar/evgraph/tree/main/docs/specs) (Plugin Extension Specification) |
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
