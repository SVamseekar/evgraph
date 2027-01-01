# Rule Evaluation Specification (RES)

**Version:** 0.2 (Proposed)
**Status:** Draft — not an industry standard. This is a proposed specification for the `evgraph` open-source Python ecosystem. It is expected to change based on findings from the reference implementation.

**Changes from 0.1:** a rule may declare an evidence strength (§3.1), a rule should answer whenever the graph holds its subject (§3.2), and a finding may carry a reason (§4.1, §4.2). Rules and findings that are valid under 0.1 stay valid. ADR-0010 and ADR-0011 in `docs/ARCHITECTURE.md` give the reasons for these changes.

---

## 1. Scope and Non-Goals

### 1.1 Scope

RES defines how a **Rule** evaluates an **Evidence Graph** (EGS) and produces **Finding**s. It specifies:

- The `Rule` interface and the invariants every rule must satisfy
- The `Finding` structure
- The evidence-level hierarchy's confidence-inheritance rule, formalized as a type invariant on `Finding.level`
- The outcome vocabulary a `Finding` may use to express agreement/disagreement with a rule's expectation
- Two optional statements: how the evidence behind a rule is known, and why a finding lacks evidence
- Lifecycle and reproducibility guarantees for rule evaluation

RES exists to test one hypothesis: **that graph evaluation can produce explainable, traceable findings without ever claiming an epistemic certainty the evidence graph itself does not support, and without issuing a compliance verdict.** As with EGS, every concept here is included because a concrete case in the `evgraph` reference implementation required it.

### 1.2 Fundamental Principle

> **Information flow in RES is monotonic with respect to epistemic certainty. Rule evaluation must never produce a finding that is presented as more certain than either its supporting evidence or the reasoning process used to derive it.**

Every other rule in this document is a consequence of this principle, not an independent design choice. §4.3 formalizes it as a type invariant.

### 1.3 Non-Goals (v0.2)

| Deferred concept | Why deferred |
|---|---|
| **Requirement / Assessment aggregation** | RES defines only `Rule → Finding`. It does not define how multiple findings combine into a higher-level object. **Grouping findings under a requirement lives above RES:** a framework pack links requirements to rules, and `evgraph` does the grouping. A rule and a finding know nothing about it. See `docs/ARCHITECTURE.md` ADR-0010 for the decision and PES §3.4 for packs. How it came to this: **First resolution attempt (Stage 3):** with `evgraph-rules` now a real, independently-versioned package containing two rules (`approval-precedes-deployment`, `dataset-manifest-complete`), no natural Requirement-level grouping emerged between them — they evaluate unrelated governance artifacts (deployment workflow vs. dataset metadata) and share nothing beyond both implementing `Rule`. This is evidence *against* "rule-pack membership" being a meaningful aggregation boundary, not merely an absence of evidence. The sharper trigger named then, multiple rules evaluating one externally identifiable obligation (ADR-0006), was met by task PW.7.2 of NIST SSDF 1.1. |
| **Recommendation generation** | A rule identifying a deviation does not imply it can prescribe a fix. Recommendations, if they exist, are a separate layer built on top of `Finding`, not a field within it. |
| **Rule scheduling, dispatch, and indexing** | RES defines what a rule *is* (a pure function over a graph), not how an engine schedules, parallelizes, or optimizes rule execution. That is APS/engine territory. In particular, RES does not define a subscription or node-type-filtering mechanism — a rule receives the whole graph and uses EGS's traversal operations (EGS §6) itself. |
| **Confidence combination across findings** | If two findings about the same subject disagree or reinforce each other, RES does not define how to combine their confidence. No reference case has required this yet. Grouping under a requirement (above) does not combine confidence either: every finding keeps its own level. |
| **Compliance verdicts, severity, or PASS/FAIL** | Explicitly and permanently out of scope — not a "not yet," but a hard boundary. See §1.1 and the project README. A `Finding.outcome` expresses agreement with a rule's own stated expectation, never a legal or regulatory judgment. |

If a future version of RES adds any of the above, it must cite the specific reference-implementation case that required it, per §1.1.

---

## 2. Core Terminology

| Term | Definition |
|---|---|
| **Rule** | A pure function that evaluates an `EvidenceGraph` and produces zero or more `Finding`s. |
| **Reasoning Class** | An `EvidenceLevel` (EGS §3.4) declared by a rule, representing the strongest epistemic claim its reasoning *process* can support — independent of the evidence level of the nodes it happens to cite. |
| **Evidence Strength** | An optional statement by a rule of how the evidence it reads is known: `RECORDED_BY_PLATFORM`, `CROSS_CHECKED` or `FOUND_ONLY` — see §3.1. Independent of evidence level. |
| **Finding** | A rule's output: a traceable, evidence-cited statement of what was observed, together with whether it matches the rule's own declared expectation. Never a verdict. |
| **Outcome** | One of `EXPECTATION_MET`, `EXPECTATION_NOT_MET`, `INCONCLUSIVE` — see §4.2. Expresses agreement with the rule's expectation, not compliance with any external standard. |
| **Reason** | An optional statement by a finding of why it could not rest on the evidence it looked for: `NOT_THERE`, `NOT_ALLOWED_TO_LOOK`, `DID_NOT_LOOK` or `MAY_BE_DELETED` — see §4.2. |

Terms defined in EGS (`EvidenceGraph`, `EvidenceNode`, `EvidenceEdge`, `EvidenceLevel`, `trace`) are used here as defined there and are not redefined. `Requirement` is defined in PES §2. `Assessment` and `Recommendation` are defined nowhere and are out of scope (§1.3).

---

## 3. Rule Model

### 3.1 Rule Interface

```
Rule:
    id: str                      # unique identifier for this rule
    name: str                    # human-readable name
    reasoning_class: EvidenceLevel   # epistemic ceiling of this rule's reasoning method
    evidence_strength: EvidenceStrength   # optional: how the evidence it reads is known

    evaluate(graph: EvidenceGraph) -> list[Finding]
```

- `evaluate` receives the complete, immutable `EvidenceGraph` (EGS §3.5, §4) and returns zero, one, or many `Finding`s.
- A rule uses the traversal operations guaranteed by EGS §6 (`neighbors`, `ancestors`, `descendants`, `trace`) to navigate the graph. RES defines no additional query mechanism.
- Rules may return findings in arbitrary order; consumers MUST NOT depend on list order to infer meaning (e.g., severity, priority, or sequence).
- `reasoning_class` is declared once per rule, not computed. It describes the method — e.g., an exact-equality/existence check declares `STRUCTURAL`; a cross-node timestamp comparison declares `CONSISTENCY`; a fuzzy-matching or pattern-based check declares `HEURISTIC`; a rule requiring human-level judgment to be reliable (including any LLM-assisted evaluation) declares `INTERPRETIVE`.
- `evidence_strength` is optional and declared once per rule. It says where the proof comes from, while an evidence level says how much interpretation was needed. The two are never merged, and strength has no part in computing `Finding.level` (§4.3).

```
EvidenceStrength (enum, strongest first):
    RECORDED_BY_PLATFORM     # the platform recorded the event or setting itself, e.g. a review on GitHub
    CROSS_CHECKED            # something was found, and an independent record agrees with it
    FOUND_ONLY               # something was found, and nothing else confirms it
```

- A rule without `evidence_strength` is valid and is evaluated like any other. A framework pack cannot link to it (PES §3.4). In `evgraph-core`, `rule_strength(rule)` reads the field. It returns `None` when the rule does not declare it, and raises an error when the value is not an `EvidenceStrength`. Evgraph reads the field only when a pack links the rule, so a wrong value has no effect before that.
- Nothing can check whether a rule declares its strength honestly, just as nothing can check `reasoning_class`.

### 3.2 Rule Invariants

A conforming `Rule` implementation MUST satisfy:

1. **Purity** — no mutation of the input graph, no mutation of state shared with other rules, no side effects (no I/O, no network calls, no persistence).
2. **Evgraphiary closure** — every `cited_node_ids` entry in every `Finding` a rule returns must be the `id` of a node present in the input graph. A rule must not cite evidence that does not exist in the graph it was given.
3. **Order independence** — the result of evaluating a set of independent rules must not depend on the order in which they are run.
4. **Reproducibility** — given the same `EvidenceGraph` and the same rule implementation, `evaluate` must produce identical `Finding`s. This follows from purity but is stated separately because it is the property that makes rules testable, cacheable, and auditable: a `Finding` must be re-derivable from its cited evidence at any later time, not merely produced once.

**An answer for its subject.** A rule SHOULD return at least one `Finding` whenever the graph holds its subject, which is the kind of evidence the rule is about. When the subject is there and the evidence is not, the finding says so with an outcome and, where it applies, a reason (§4.2). Silence leaves a reader unable to tell "nothing found" from "nothing checked". A rule that stays silent remains valid. A report by framework then says that the check gave no answer.

Six built-in rules are about a release: `release-history-continuous`, `change-has-pull-request`, `change-reviewed-by-second-person`, `approval-covers-merged-code`, `checks-passed-before-merge` and `release-checks-passed`. They always answer for a release, also for one without any changes, and stay silent about a graph without one, such as that of a model card.

The subject of the rules about security tools is the adapter's record of where it looked for known tools: in the workflow files and runs of the released commit, in the scheduled runs, or in the rules of the branch about required checks. `required-security-check-ran-on-release` needs the records of the runs and of the required checks, and `scheduled-security-scan-ran` those of the runs and of the scheduled runs. `security-tool-named-in-workflow` needs the record of the files as well as that of the tools, and `test-folder-found` needs only the record of the files. The adapter makes these records only for a report by framework. Without them these rules are silent. A tool outside the adapter's list is not recognized, so a finding says that evgraph did not recognize a tool, and never that there was none.

The subject of the rules about documents and files is the adapter's record that it listed the files of the repository at the release, or the files attached to the release. The adapter makes these records only for a report by framework. Without such a record these rules are silent. With one, each of them answers, also when nothing was found. `design-document-change-reviewed` rests on the record about the repository as well.

The rules about settings, signatures, attestations and immutable releases answer when the graph holds the adapter's record of that setting, of the signatures or of the attestations, or, for `release-immutable`, the release's `immutable` attribute. The adapter makes these only for a report by framework, and without them these rules are silent.

The same holds for the rules about advisories, Dependabot alerts and dependency updates. Each of them answers when the graph holds the adapter's record that it asked for the advisories, for the handled alerts, or for updates by a bot. The adapter makes these records only for a report by framework. It never asks for open alerts, and the findings do not say whether there are any.

The subject of the rules that compare a document, a file or a package with another record is the adapter's record of that comparison. `checksum-file-agrees-with-github` needs only this one. All others also need the record of the files, and `security-policy-agrees-with-setting` and `coding-standard-tool-ran` that of the setting or of the security tools. The record of `package-site-names-repository` is also there when the scan was not asked to read PyPI and npm, and the finding then says so. The adapter makes these records only for a report by framework. Without them these rules are silent.

---

## 4. Finding Model

### 4.1 Finding Structure

```
Finding:
    id: str                       # unique identifier for this finding
    rule_id: str                  # id of the Rule that produced this finding
    level: EvidenceLevel           # see §4.3 — computed, never declared directly
    outcome: Outcome                # see §4.2
    statement: str                  # neutral, evidence-centric assertion of what was observed
    cited_node_ids: list[str]       # subset of the input graph's node ids (§3.2.2)
    trace: list[EvidenceEdge]       # ordered path from EGS trace(), supporting the statement
    reason: Reason                  # optional: why the evidence is missing, see §4.2
```

- `trace` is a supporting lineage path returned by EGS `trace()` (EGS §6). It is not guaranteed to be a complete subgraph containing every node in `cited_node_ids` — depending on graph topology, cited nodes may not all lie on a single traceable path back to a common root. `trace` supports the `statement`; it does not redefine or constrain `cited_node_ids`.

- `statement` is a description of what was observed, phrased neutrally. It states a fact relative to the rule's expectation (e.g., "Deployment record's `deployed_at` precedes Human Approval's `approved_at`"), not a judgment about whether that fact is acceptable. Verdict, severity, or compliance language (e.g., "violation," "non-compliant," "critical") MUST NOT appear in `statement`. A `statement` SHOULD be declarative and independently understandable without reading the rule's implementation — a reader should be able to evaluate its plausibility from the statement and cited evidence alone.
- `cited_node_ids` MUST be non-empty — a `Finding` with no cited evidence is not a finding, it is an unsupported assertion, which RES does not permit. `cited_node_ids` MUST contain unique node ids (a rule must not cite the same node twice within one finding).
- A finding about missing evidence still cites something: its subject, such as the pull request or the release, and, when the adapter recorded where it looked, the node that says so. The GitHub release adapter adds one `Lookup` node per place for this purpose.
- `reason` is set only when the finding could not rest on the evidence it looked for. A finding with outcome `EXPECTATION_MET` has no reason.

### 4.2 Outcome

```
Outcome (enum):
    EXPECTATION_MET          # the observed evidence matches what the rule expected
    EXPECTATION_NOT_MET      # the observed evidence deviates from what the rule expected
    INCONCLUSIVE             # the graph does not contain enough evidence for the rule to determine a match or deviation
```

- "Expectation" belongs to the rule, not to any external legal or regulatory standard. A rule's expectation is whatever it was written to check (e.g., "approval should precede deployment"); RES makes no claim about whether that expectation is itself correct, complete, or legally required.
- `INCONCLUSIVE` exists so that a rule facing insufficient evidence produces a `Finding` saying so, rather than either fabricating a match/deviation or silently returning nothing. A rule MAY return no `Finding` at all, but it SHOULD do so only when the graph does not hold its subject (§3.2).

```
Reason (enum):
    NOT_THERE                # the place was read, and the evidence is not in it
    NOT_ALLOWED_TO_LOOK      # the platform refused to show the place
    DID_NOT_LOOK             # nobody looked
    MAY_BE_DELETED           # the platform shows nothing, and it deletes such records after some time
```

A reason explains a missing piece of evidence. It does not replace the outcome:

| Situation | Outcome | Reason |
|---|---|---|
| The evidence was read and matches the expectation | `EXPECTATION_MET` | none |
| The evidence was read and deviates from the expectation, e.g. a check failed | `EXPECTATION_NOT_MET` | none |
| A completed search found nothing, e.g. a pull request without a counting approval, or a release without changes | `EXPECTATION_NOT_MET` | `NOT_THERE` |
| The evidence is missing, and it is not certain that it never existed | `INCONCLUSIVE` | one of the other three |
| GitHub sent only part of a listing, and that part does not hold the evidence | `INCONCLUSIVE` | `DID_NOT_LOOK`; none for the rules about runs of security tools |
| The evidence was read, and it does not settle the question | `INCONCLUSIVE` | none |

- `NOT_THERE` MUST be used only where absence is certain. A platform that refuses access, or that may have deleted the record, does not show absence.
- The last row is for evidence that exists but is unclear. Two examples from the release rules: `approval-covers-merged-code` when the only approval is by an account that no longer exists, and `release-history-continuous` when GitHub answers a comparison with a result the rule does not know. When there is no earlier release to compare with, `release-history-continuous` has the reason `DID_NOT_LOOK`.
- A rule that gives no reason stays valid. A consumer MUST NOT guess one from the `statement`.
- Built-in rules use `NOT_ALLOWED_TO_LOOK` in these cases: the rules about security tools when GitHub did not show the workflow runs, the scheduled runs or all rules of the branch, `security-policy-found` when it did not show whether the owner has a policy for all repositories, and the rules about settings, attestations, immutable releases, advisories and Dependabot alerts when it did not show what they rest on. The rules about dependency updates use `DID_NOT_LOOK` when no update was recognized, because evgraph does not know every way to make one.
- The rules about security tools use `NOT_THERE` when the search was complete and recognized no tool of the adapter's list. They use `MAY_BE_DELETED` when GitHub shows no steps of a job that names a tool, or when the release is older than 90 days and no listed run can be that of the tool. `scheduled-security-scan-ran` looks at the runs of the released commit too, because GitHub does not mark scheduled runs of CodeQL's default setup. It uses `NOT_THERE` when it recognized no tool of the list in a workflow file at the release that has a schedule, or when GitHub lists no completed scheduled run of the files in which it did. It does not look for a schedule that was added after the release. When it recognized no scheduled run, it is `INCONCLUSIVE` if that setup ran on the released commit or may have: with `NOT_ALLOWED_TO_LOOK` when GitHub did not show these runs, with `MAY_BE_DELETED` when the release is older than 90 days, and without a reason when GitHub listed such a run or only part of the runs. They give no reason when a step failed, when it had not finished, was skipped or was cancelled, when the workflow file can hide a failure, when the run may have checked other code, also because the job did not check out the repository or because the tool looks at an image or an address, when part of the runs was not read, or when evgraph could not tell what a required check runs. `security-tool-named-in-workflow` and `test-folder-found` use `DID_NOT_LOOK` when something could hide a file or folder.
- The rules that compare a document, a file or a package with another record give no reason when the record disagrees. `coding-standard-tool-ran` knows no disagreement: it answers for the tools that the standard names as the rules about security tools do, so it uses `NOT_THERE` when the search was complete and did not recognize them. All seven use `NOT_THERE` when there is nothing to compare, and `DID_NOT_LOOK` when evgraph did not read what it needed, as `package-site-names-repository` does when the scan was not asked to read PyPI and npm. The three about documents and `code-owner-approved-change` also use `NOT_ALLOWED_TO_LOOK` when GitHub did not show what they rest on. When no component disagrees, but evgraph read none of the lockfiles in the top folder, or did not read one that it could have compared with components in the SBOM, `sbom-agrees-with-lockfile` is `INCONCLUSIVE`, even if another lockfile agrees. The reason is `DID_NOT_LOOK`, or `NOT_ALLOWED_TO_LOOK` if GitHub refused to show each of the unread lockfiles that the answer rests on. When evgraph compared components but GitHub sent only part of the list of files, the rule is `INCONCLUSIVE` with `DID_NOT_LOOK`, because evgraph may not have seen another lockfile. `security-policy-agrees-with-setting` is `INCONCLUSIVE` without a reason when a policy mentions private reporting and it is unclear whether it asks for it. So is `sbom-agrees-with-lockfile` when no component disagrees and evgraph read the lockfiles that it needed, but the lockfile has no entry for one, another lockfile may explain another version, or the lockfile settles none of the versions that the SBOM names for a language, and `code-owner-approved-change` when the only open question is whether an approval came from a second person.

### 4.3 Confidence-Inheritance Invariant (Finding.level)

The evidence-level hierarchy (EGS §3.4) is ordered from most to least certain:

```
STRUCTURAL  >  CONSISTENCY  >  HEURISTIC  >  INTERPRETIVE
(most certain)                        (least certain)
```

Define `leastCertain(a, b)` as the level further right in this ordering (i.e., the more epistemically weaker of the two).

> **`Finding.level` is always computed. It is never declared directly by a rule author, and no rule implementation may override it.** This is one of the defining guarantees of the entire system: no matter how a rule is written, its output cannot claim more certainty than its inputs support.

**Invariant:** `Finding.level` MUST be computed, never declared directly by the rule author, as:

```
Finding.level = leastCertain(
    rule.reasoning_class,
    leastCertain(evidence_level of every node in cited_node_ids)
)
```

In prose: a finding's level is the least-certain level among the rule's own reasoning class and the evidence levels of every node it cites. A `Finding` can never be presented as more certain than either its weakest input evidence or the reasoning method that produced it. This is the formalization of §1.2's Fundamental Principle and directly extends EGS §3.4's statement that "RES findings inherit and may only lower confidence relative to the evidence levels of the nodes they cite."

This computation is why `reasoning_class` (§3.1) is a necessary concept distinct from evidence level: a rule performing inference over purely `STRUCTURAL` nodes (e.g., pattern-matching across several structural facts to infer an undocumented change) still introduces its own epistemic weakness, which the evidence levels of its inputs alone would not capture.

---

## 5. Lifecycle

- A `Finding` is produced by exactly one `evaluate()` call of exactly one `Rule`, over exactly one `EvidenceGraph` snapshot (EGS §4). It is not mutated afterward.
- `Finding`s are not combined, aggregated, or reconciled with each other in RES (§1.3). A consumer receives the flat list of `Finding`s produced by running a set of rules over a graph; anything beyond that list is out of scope.
- Because rules are pure and reproducible (§3.2), re-running the same rule over the same graph snapshot is always safe and must yield identical findings — RES defines no separate caching mechanism, since reproducibility makes external caching trivially correct.

---

## 6. Serialization Format

- The canonical serialization of a `Finding` is JSON, with the structure in §4.1 encoded directly.
- `EvidenceLevel`, `Outcome` and `Reason` values serialize as their enum name strings (e.g., `"STRUCTURAL"`, `"EXPECTATION_NOT_MET"`).
- `reason` is left out when a finding has none.
- `evidence_strength` belongs to the rule and is not part of a serialized `Finding`.
- Schema versioning: every serialized `Finding` (or collection thereof) MUST include a `res_version` field (`"res_version": "0.2"`), matching EGS's `egs_version` convention (EGS §5). The version is the same for every finding, also for one that uses nothing new.
- No further compatibility guarantees are made in v0.2 (see §7).

---

## 7. Compatibility and Versioning Rules

- RES versions follow `MAJOR.MINOR`. v0.2 is pre-1.0: no compatibility guarantees are made between 0.x versions.
- A breaking change to the `Rule` or `Finding` structural model (§3, §4) requires a version bump and must cite the reference-implementation case that required it, per §1.1.
- Rule packs SHOULD declare which RES version they were built against (`res_version`, §6).

---

## 8. Extension Points

RES defines exactly one extension point: **rule authorship itself** — any implementation of the `Rule` interface (§3.1) satisfying the invariants in §3.2 is a conforming rule, regardless of what it checks or how it traverses the graph.

No rule-pack packaging format, plugin discovery mechanism, or rule-registration protocol is defined here. Those belong to PES, not RES, which governs only the evaluation contract between a graph and a rule.

---

## 9. Conformance Requirements

An implementation conforms to RES v0.2 if it:

1. Represents rules as pure functions matching the interface in §3.1, satisfying all invariants in §3.2.
2. Represents findings as the structure in §4.1, with `cited_node_ids` a non-empty subset of the input graph's node ids.
3. Computes `Finding.level` exactly per the invariant in §4.3 — never allowing a rule to declare a finding's level directly.
4. Uses only the outcome vocabulary in §4.2, with no additional verdict, severity, or compliance labels, and only the reasons in §4.2.
5. Can serialize findings to the JSON format in §6, including the `res_version` field.
6. Accepts rules without `evidence_strength` and findings without `reason`.
7. Does not claim support for any item listed as a non-goal in §1.3 under the name "RES."

---

## 10. Illustrative Example

Continuing EGS §10's example graph (a Model Card, a Human Approval, and a Deployment Record, where the deployment's `deployed_at` precedes the approval's `approved_at`):

```json
{
  "res_version": "0.2",
  "rule_id": "approval-precedes-deployment",
  "findings": [
    {
      "id": "f1",
      "rule_id": "approval-precedes-deployment",
      "level": "CONSISTENCY",
      "outcome": "EXPECTATION_NOT_MET",
      "statement": "DeploymentRecord n3 has deployed_at (2026-06-10T00:00:00Z) preceding the approved_at (2026-06-15T00:00:00Z) of the HumanApproval n2 it requires.",
      "cited_node_ids": ["n2", "n3"],
      "trace": [
        {"source_id": "n3", "target_id": "n2", "type": "REQUIRES_APPROVAL", "observed_at": "2026-07-28T00:00:00Z"}
      ]
    }
  ]
}
```

The rule `approval-precedes-deployment` declares `reasoning_class: CONSISTENCY` (it cross-references two structural timestamps). Both cited nodes (`n2`, `n3`) are `STRUCTURAL` (EGS §10). Per §4.3: `leastCertain(CONSISTENCY, leastCertain(STRUCTURAL, STRUCTURAL)) = leastCertain(CONSISTENCY, STRUCTURAL) = CONSISTENCY`. The finding's `statement` reports the observed fact and its `outcome` reports that it deviates from the rule's expectation — it does not say "violation" or "non-compliant."

A finding about missing evidence carries its reason. This one is about a release that has no checks left on GitHub:

```json
{
  "res_version": "0.2",
  "id": "f2",
  "rule_id": "release-checks-passed",
  "level": "CONSISTENCY",
  "outcome": "INCONCLUSIVE",
  "statement": "v1.0.0: GitHub shows no check from before release; it removes old check records after some time",
  "cited_node_ids": ["release_v1.0.0", "lookup_checks"],
  "trace": [],
  "reason": "MAY_BE_DELETED"
}
```

---

## Appendix: Open Questions

Tracked here, not resolved, per the grounding discipline in §1.1 — each requires a concrete reference-implementation case before being addressed:

- Do rules ever need to cite other findings (not just graph nodes) as input — e.g., a higher-order rule that reasons over the output of other rules? No reference case has required this; `cited_node_ids` only ever references `EvidenceNode`s.
- Does confidence ever need to *combine* (not just inherit downward) across multiple findings about the same subject? (§1.3)
- Does a `Finding` represent a directly observed relationship or a conclusion inferred by rule evaluation? RES treats these as the same thing (a `Finding` is simply "what a rule determined"). Future work may distinguish them if a reference implementation demonstrates value in doing so — e.g., separating "the graph contains nodes A and B with edge E" from "therefore the rule concludes X" as two different traceable claims.
