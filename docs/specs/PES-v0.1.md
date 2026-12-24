# Plugin & Extension Specification (PES)

**Version:** 0.1 (Proposed)
**Status:** Draft — extracted, not designed in advance. Like RPS, PES is a Type B/emergent specification (ADR-0002): it documents the discovery mechanisms the reference implementation built and ran, for rules (`evgraph/src/evgraph/discovery.py`) and for framework packs (`evgraph/src/evgraph/packs/`), not a speculative plugin architecture. It is scoped to exactly what those mechanisms do.

---

## 1. Scope and Non-Goals

### 1.1 Scope

PES defines how `evgraph` discovers `Rule` implementations and framework packs distributed in independently-installed packages, without `evgraph`'s source code naming them. It specifies:

- The entry_point group names that rules and packs are registered under
- What a registering package must declare
- The discovery and instantiation behavior `evgraph` performs
- The one behavioral guarantee this buys: a rule pack becomes visible to `scan()` by being installed, with no change to `evgraph`
- The file format of a framework pack, and how one is chosen (§3.4, §3.5)

### 1.2 What Was Actually Built (the grounding for this document)

Before PES was written, `evgraph-rules`' `pyproject.toml` was given:

```toml
[project.entry-points."evgraph.rules"]
approval_precedes_deployment = "evgraph_rules.approval_precedes_deployment:ApprovalPrecedesDeploymentRule"
dataset_manifest_complete = "evgraph_rules.dataset_manifest_complete:DatasetManifestCompleteRule"
```

and `evgraph/src/evgraph/discovery.py` was given exactly this:

```python
from importlib.metadata import entry_points

def discover_rules() -> list[Rule]:
    rules = []
    for ep in entry_points(group="evgraph.rules"):
        rule_class = ep.load()
        rules.append(rule_class())
    return rules
```

`scan.py`'s hardcoded `_MODEL_CARD_RULES = [ApprovalPrecedesDeploymentRule()]` list was then replaced with a call to `discover_rules()`. This was verified to work: both reference rules are discovered and run, and each rule's own graph-relevance check (matching on node/edge `type`, already required by RES's design — not new discovery logic) means an irrelevant rule contributes no findings rather than erroring. For rules, PES v0.1 documents exactly this mechanism.

Framework packs were added later in the same way, once one real framework, NIST SSDF 1.1, needed them (`docs/ARCHITECTURE.md` ADR-0010). The package `evgraph-ssdf` registers its files, and `evgraph.packs` finds, reads and checks them. §3.4 and §3.5 describe what that code does.

### 1.3 Non-Goals (v0.1)

| Deferred concept | Why deferred |
|---|---|
| **Discovery for reporters** | Reporters are selected explicitly by the caller (`report.to_markdown()`, `report.to_sarif()`) — a different usage pattern than rules, which all run automatically against every graph. No reference case demonstrates reporters need to be discovered rather than directly chosen. |
| **Discovery for adapters** | Stage 2 validated APS-Core with two adapters, both explicitly constructed (`ModelCardAdapter()`, `DatasetManifestAdapter()`). No reference case demonstrates adapters need dynamic discovery; they remain immature relative to rules in this respect (`docs/ARCHITECTURE.md` ADR-0006's "multiplicity alone does not justify an abstraction" applies here too — two adapters is not evidence of a discovery need). |
| **Plugin lifecycle hooks (init/teardown/config)** | The reference mechanism does nothing beyond `entry_points(...).load()` and instantiation with no arguments. No hook, callback, or configuration-injection mechanism exists or is demonstrated as needed. |
| **Rule applicability metadata / dispatch filtering** | Every discovered rule currently runs against every graph; an irrelevant rule simply produces no findings by checking node/edge `type` itself (this was already required of rules, not new PES behavior). A rule declaring which node/edge types it applies to, so an engine could skip calling `evaluate()` entirely for irrelevant rules, would be a real optimization once the number of installed rules grows large enough to matter — but with two reference rules, there is no evidence this matters yet. Logged as an open question (Appendix), not built. |
| **Discovery ordering guarantees** | `discover_rules()` returns rules in whatever order `importlib.metadata.entry_points()` yields them. Per RES §3.1 (a `Rule`'s return order carries no meaning) and RPS §3.2.1 (a consumer must not infer meaning from finding order), discovery order is likewise not a meaningful property, and PES makes no guarantee about it. |
| **Code in a framework pack** | A pack is data (ADR-0010). What one framework needs to know about the evidence, others may need too, so it belongs in a rule. |
| **Non-Python / non-entry_points discovery mechanisms** | PES v0.1 documents the one mechanism built (Python `importlib.metadata` entry_points). Alternative discovery schemes (a config file, a registry service, namespace packages) are not considered, since none was built or demonstrated as necessary. |

If a future version of PES adds any of the above, it must cite the specific reference case that required it.

---

## 2. Core Terminology

| Term | Definition |
|---|---|
| **Entry point group** | A named group (`"evgraph.rules"` or `"evgraph.packs"`) under which installed packages register importable objects, per Python's standard `importlib.metadata` / packaging entry_points mechanism. |
| **Registration** | A package declares a `Rule` implementation under the `"evgraph.rules"` group, or its framework packs under `"evgraph.packs"`, in its own `pyproject.toml`, making them discoverable without `evgraph` naming the package. |
| **Discovery** | The act of enumerating all registered entry points in a group across every installed package and loading/instantiating each. |
| **Requirement** | One externally defined obligation, such as task PW.7.2 of NIST SSDF 1.1. A pack file and the reports call it a *task*. |
| **Pack** (framework pack) | A data file that lists the requirements of one version of one framework and links each one to rules by rule ID. It holds no code. Not the same as a rule pack, which is a package of `Rule` implementations. |

Terms defined in RES (`Rule`, `Finding`, `Evidence Strength`, `Reason`) are used here as defined there.

---

## 3. Discovery Contract

### 3.1 Entry Point Group

Rules are registered under the entry_point group name `"evgraph.rules"`. A package registers one entry per `Rule` implementation it provides:

```toml
[project.entry-points."evgraph.rules"]
<entry-name> = "<module.path>:<ClassName>"
```

- `<entry-name>` is an arbitrary, package-chosen string identifying the entry (not necessarily the same as `Rule.id`, though the reference implementation happens to use matching names for readability). PES does not require these to match.
- `<ClassName>` MUST be constructible with no required arguments — `discover_rules()` calls it as `rule_class()`.
- `<ClassName>` MUST satisfy the `Rule` protocol (RES §3.1) once instantiated.

### 3.2 Discovery Behavior

`evgraph.discovery.discover_rules()` is the one conforming discovery operation:

1. Enumerate every entry point registered under `"evgraph.rules"` across all installed distributions (via `importlib.metadata.entry_points(group="evgraph.rules")`).
2. For each, load the referenced class and instantiate it with no arguments.
3. Return the resulting list of `Rule` instances, in whatever order the underlying `entry_points()` call yields — no ordering guarantee is made (§1.3).

### 3.3 What Installing a Rule Pack Achieves

Per this mechanism, installing any package that registers one or more entries under `"evgraph.rules"` — including a third-party package `evgraph` has never imported — makes those rules run automatically the next time `discover_rules()` is called (i.e., the next `scan()` or `scan_dataset_manifest()` invocation), with zero change to `evgraph`'s source code. This is the concrete behavior Stage 4's exit condition requires.

### 3.4 Framework Packs

#### Registration

Packs are registered under the entry_point group name `"evgraph.packs"`. An entry names a Python **package**, not a class:

```toml
[project.entry-points."evgraph.packs"]
<entry-name> = "<package>"

[tool.setuptools.package-data]
<package> = ["*.json"]
```

- Every `.json` file directly in that package is one pack: one version of one framework. Files in folders below it are not read. A package can hold several packs. Any other JSON file beside them counts as a broken pack.
- `<entry-name>` has no meaning. The name of the framework comes only from the file.
- `<package>` must be a package and not a single module. Evgraph imports it to find its files, so it should hold nothing but an empty `__init__.py`.

#### Choosing a pack

`evgraph.load_framework(framework)` returns the pack to use. `evgraph release --framework` and `scan_release(framework=...)` go through the same steps.

| Asked for | Result |
|---|---|
| nothing | The installed framework in its newest version. With none installed, no pack is used. With several frameworks installed, it is an error that lists them. |
| `NAME` | The newest installed version of that framework |
| `NAME@VERSION` | That version |
| `none` | No pack is used, and installed packs are not even read |

- Case does not matter in what is asked for.
- Versions are compared part by part, split at the dots. Numbers are compared as numbers, so `1.10` is newer than `1.9`. At the same place a number is above text, so `1.1` is newer than `1.draft`.
- When the version that would be chosen is installed twice, that is an error that names both files. Two copies of a version that is not chosen are not an error.
- Only the chosen file is read in full. Of the others, evgraph reads the metadata, and *broken* below means that this fails.
- When a framework is named, a broken file **of that framework** is an error, because it could be the newest version. The exception is `NAME@VERSION` when that version was found in a readable file. A broken file of another framework is not an error.
- When a framework is named, a broken file that does not say which framework it is for is not an error if the named framework is found. If it is not found, the message lists the file under "Could not be read".
- When no framework is named, any broken file is an error.
- An entry whose package cannot be imported or read is always an error, unless `none` is asked for.

#### Rules and strength

The chosen pack is checked against the installed rules. Each of these is an error that names the pack, the task and the rule:

- A linked rule is not installed, or is registered more than once.
- A linked rule declares no evidence strength (RES §3.1).
- The link gives a strength above the one the rule declares. A link may only lower it.

#### Grouping

The findings of the linked rules are grouped under each task. No finding is changed.

1. Only a finding with the outcome `EXPECTATION_MET`, from a rule linked with `use` = `counts`, is evidence for the task. A `related` rule is shown and changes nothing. One case is left out of the text report: a related `approval-covers-merged-code` that has no approved change to judge, when `change-reviewed-by-second-person` is linked to the same task and already says so.
2. With evidence, the task shows the strongest strength among the counting rules that have such a finding. The strength in the link and the task's `strongest` limit it.
3. Without evidence, the task shows the reasons of the counting rules' findings. A task without linked rules has the reason `DID_NOT_LOOK`. A `claimed-only` task has neither a strength nor a reason.
4. A linked rule that returned no finding is reported as having given no answer.
5. Nothing is averaged or added up across tasks, and no task gets a verdict.

**A rule meant to be linked from a pack should return one finding per change** when it judges changes, and cite the pull request or commit first. The report counts findings to say "5 of 9 changes". Two findings about the same change would count twice.

### 3.5 Pack File Format

A pack is an [OSCAL](https://pages.nist.gov/OSCAL/) catalog in JSON. Evgraph's own data are OSCAL properties (`props`) with the namespace

```
https://github.com/SVamseekar/evgraph/ns/oscal
```

This is pack format `1`. In the tables, every property needs this namespace, except OSCAL's own, such as `label`.

**The catalog**, in `metadata.props`:

| Property | Value |
|---|---|
| `pack-format` | `1` |
| `framework` | The name used with `--framework`: lower-case letters, digits and `-`. Not `none`. |
| `framework-version` | For example `1.1` |
| `framework-name` | The name shown to readers |
| `question` | A question that tasks are shown under. The property's `class` is the question's id. One property per question, in the order of the report. |

**Controls.** Groups may be nested, and controls are found at any depth. The `class` of a control is `task` or `retired`. A `retired` control is a number that the framework no longer uses; evgraph skips it. A pack needs at least one task.

**A task** is a control with an `id`, a `title` and:

| Where | Name | Value |
|---|---|---|
| `props` | `strongest` | Required. The strongest evidence a repository could show: `recorded-by-platform`, `found-and-cross-checked`, `found-only`, or `claimed-only` for a task that cannot be seen in a repository. |
| | `question-id` | The `class` of a question. Required unless `claimed-only`. |
| | `position` | A whole number, the place under the question. Unique within the question. Required unless `claimed-only`. |
| | `expert-review` | `not-reviewed`, which is also the meaning when it is missing, or `reviewed`. |
| | `reviewer`, `review-date`, `review-link`, `review-fingerprint` | Required when `reviewed`. The date has the form `2026-01-31`. |
| | `changed-on` | Optional date on which the meaning of the task changed |
| `links` | `rel: reference` | Required, exactly one. Its `text` is the source of the task. |
| `parts` | `statement` | Required, exactly one. Its `prose` is the framework's own text. |
| | `does-not-show` | What the evidence does not show, written to follow "Does not show". Required unless `claimed-only`. |
| | `assessment-method` | One per linked rule. A `claimed-only` task has none. |

**A linked rule** is a part named `assessment-method`:

| Where | Name | Value |
|---|---|---|
| `props` | `rule-id` | Required. The `id` of the rule. The same rule may be linked only once in a task. |
| | `use` | Required: `counts` or `related` |
| | `strength` | Optional: one of the first three values of `strongest`. Lowers the rule's own strength for this task. |
| `parts` | `assessment-objects` | Required. Its `prose` says what the rule looks for. |
| `links` or `props` | `rel: reference`, or `own-judgement` | Why the rule speaks to the task: the `text` of a reference to the framework, or the pack author's own judgement. Exactly one of the two. |

`found-and-cross-checked` is the strength that RES calls `CROSS_CHECKED`. The other names match.

**Reviews.** A review holds for the mapping that was reviewed. `review-fingerprint` is `sha256:` and a hash of the title, the statement, the linked rules with their `use` and `strength`, `strongest`, and the `does-not-show` text (`evgraph.packs.task_fingerprint`). When one of them changes, the task counts as not reviewed again. The layout of the file, the order of the rules and the reasons for linking them are not part of the hash.

**Mistakes.** Evgraph refuses a pack rather than guess, because a property that is ignored could make a pack claim more than its author wrote. Besides a missing or unknown value, these are errors:

- In the catalog's metadata, on a task or on a linked rule: a property in evgraph's namespace with a name that the table for that place does not have
- In the same three places: a property with a name from that table and no namespace
- A property given twice where one is expected
- A key given twice in one JSON object
- A question id, a task id or a position within a question given twice
- A pack without any task

Properties in any other namespace belong to somebody else and are ignored. Properties without a namespace that are not evgraph's, such as `label`, are ignored too. So are parts with a name that is not in the tables: a misspelled `assessment-method` is not reported, and its rule is not linked.

The message has the form `the pack <package>/<file> is broken: <task id>: <problem>`. The task id is left out when the problem is not in a task.

**Format numbers.** Since unknown property names are errors, a new property name needs a new format number. An evgraph that meets a newer number says `the pack <package>/<file> needs a newer evgraph (pack format 2, this evgraph reads 1)`.

---

## 4. Compatibility and Versioning Rules

- PES versions independently of EGS, RES, APS, and RPS (same independence rule as APS-Core §5, RPS §4).
- A breaking change to an entry_point group name or discovery behavior (§3) requires a version bump and must cite the reference case that required it.
- The pack file format has its own number, `pack-format` (§3.5).

---

## 5. Conformance Requirements

An implementation conforms to PES v0.1 only if it:

1. Registers `Rule` implementations under the `"evgraph.rules"` entry_point group (§3.1), each constructible with no required arguments.
2. Discovers rules via `importlib.metadata.entry_points(group="evgraph.rules")`, loading and instantiating each (§3.2).
3. Makes no ordering guarantee over discovered rules (§3.2.3).
4. Registers framework packs under the `"evgraph.packs"` entry_point group as data files in the format of §3.5, and chooses, checks and groups them as in §3.4.
5. Does not claim discovery support for reporters or adapters under the name "PES" (§1.3) — those remain explicitly constructed in v0.1.

---

## Appendix: Open Questions for v0.2

- Does reporter or adapter discovery ever get demonstrated as necessary, once more of either exist? (§1.3)
- Does the number of installed rules ever grow large enough that running every discovered rule against every graph (with irrelevant rules self-filtering via node/edge type checks) becomes a real performance problem, justifying rule-declared applicability metadata the engine could use to skip calling `evaluate()` for irrelevant rules? No evidence for this exists with two reference rules.
- Should `<entry-name>` be required to match `Rule.id`, to make registration and runtime identity consistent? No reference case has needed this yet — the two existing entries happen to match by convention, not by requirement.

---

## Related documents

- `docs/ARCHITECTURE.md` — ADR-0002 (Type A vs. Type B specification timing); ADR-0006 (multiplicity alone does not justify an abstraction), which is why reporter/adapter discovery remains deferred here; ADR-0010 (requirements group findings, and packs are data).
- `docs/ROADMAP.md` — Stage 4 defines what PES is scoped to extract from.
- `docs/specs/RES-v0.2.md` — the `Rule` interface every discovered entry must satisfy.
- `reference/python/evgraph/src/evgraph/discovery.py` — the mechanism this specification was extracted from.
- `reference/python/evgraph/src/evgraph/packs/` and `framework.py` — finding, reading and checking packs, and grouping findings.
- `reference/python/evgraph-ssdf/` — the reference framework pack.
- `reference/python/evgraph-rules/pyproject.toml` — the reference registration this specification was extracted from.
