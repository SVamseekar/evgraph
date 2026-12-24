from __future__ import annotations

from dataclasses import dataclass

from evgraph_core import EvidenceEdge, EvidenceGraph, Finding

from evgraph.framework import FrameworkResult
from evgraph.reporters.framework_text_reporter import to_framework_text
from evgraph.reporters.json_reporter import to_dict, to_json
from evgraph.reporters.markdown_reporter import to_markdown
from evgraph.reporters.oscal_reporter import (
    to_oscal_assessment_results,
    to_oscal_assessment_results_dict,
)
from evgraph.reporters.sarif_reporter import to_sarif, to_sarif_dict
from evgraph.reporters.text_reporter import to_text

FORMAT_MESSAGE = (
    "with a framework, only text output is available. Use --framework none for the other formats."
)


@dataclass(frozen=True)
class Report:
    """Wraps one EvidenceGraph and the Findings produced by evaluating it.

    With a `framework`, `to_text` reports by its tasks, and every other format raises ValueError.
    """

    graph: EvidenceGraph
    findings: tuple[Finding, ...]
    framework: FrameworkResult | None = None

    def trace(self, node_id: str) -> list[EvidenceEdge]:
        """Delegates to EGS §6 EvidenceGraph.trace()."""
        return self.graph.trace(node_id)

    def _refuse_framework(self) -> None:
        if self.framework is not None:
            raise ValueError(FORMAT_MESSAGE)

    def to_dict(self) -> dict:
        self._refuse_framework()
        return to_dict(self.graph, list(self.findings))

    def to_json(self, *, indent: int | None = 2) -> str:
        self._refuse_framework()
        return to_json(self.graph, list(self.findings), indent=indent)

    def to_markdown(self) -> str:
        self._refuse_framework()
        return to_markdown(self.graph, list(self.findings))

    def to_text(self, *, ignored: frozenset[str] = frozenset()) -> str:
        """Grouped text for a terminal.

        `ignored` names rules the gate leaves out. They are marked, but not in the report of a framework.
        """
        if self.framework is not None:
            return to_framework_text(self.graph, self.framework)
        return to_text(self.graph, self.findings, ignored=ignored)

    def to_sarif_dict(self) -> dict:
        self._refuse_framework()
        return to_sarif_dict(self.graph, list(self.findings))

    def to_sarif(self, *, indent: int | None = 2) -> str:
        self._refuse_framework()
        return to_sarif(self.graph, list(self.findings), indent=indent)

    def to_oscal_assessment_results_dict(self) -> dict:
        self._refuse_framework()
        return to_oscal_assessment_results_dict(self.graph, list(self.findings))

    def to_oscal_assessment_results(self, *, indent: int | None = 2) -> str:
        self._refuse_framework()
        return to_oscal_assessment_results(self.graph, list(self.findings), indent=indent)
