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

So far it links evgraph rules to one task only, PW.7.2. Two of them count as
evidence. The third, `approval-covers-merged-code`, is related: it shows when an
approval is not on the last commit of a pull request, and never changes the
status of the task.

## What to know before you use it

- **NIST did not make or endorse this pack.** The text of the tasks is NIST's.
  Everything else is evgraph's own reading of it.
- **The mapping was not reviewed by an expert.**
- **Most tasks are not checked yet.** Rules are linked only to PW.7.2, code
  review and code analysis.
- 12 of the 42 tasks, such as security training, cannot be seen in a repository
  at all.
- **`--gate --strict` fails for every release for now**, because evgraph does not
  look for code analysis tools yet. To leave that rule out, add
  `--ignore code-analysis-ran-on-release` or use `--framework none`.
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
