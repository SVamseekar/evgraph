from __future__ import annotations

import re
from pathlib import Path

from evgraph_core import AdapterError, EvidenceGraph

from evgraph.adapters._github_client import GitHubClient, GitHubError, find_token, repo_from_git_remote
from evgraph.adapters.dataset_manifest import DatasetManifestAdapter, DatasetManifestArtifact
from evgraph.adapters.github_release import ADAPTER_NAME, ADAPTER_VERSION, GitHubReleaseAdapter, GitHubReleaseSource
from evgraph.adapters.mlflow_adapter import MLflowAdapter, MLflowModelSource
from evgraph.adapters.model_card import ModelCardAdapter, ModelCardArtifacts
from evgraph.compose import compose_graphs
from evgraph.discovery import discover_rules
from evgraph.framework import group_findings
from evgraph.packs import Pack, check_rules, load_framework
from evgraph.report import Report


class NoRulesDiscoveredError(RuntimeError):
    """No Rule is registered under the "evgraph.rules" entry_point group, so nothing can be evaluated."""


def _evaluate_graph(graph: EvidenceGraph, pack: Pack | None = None) -> Report:
    rules = discover_rules()
    if not rules:
        raise NoRulesDiscoveredError(
            'no rules are registered under the "evgraph.rules" entry point group; install evgraph-rules'
        )
    findings: list = []
    for rule in rules:
        findings.extend(rule.evaluate(graph))
    framework = None if pack is None else group_findings(pack, rules, findings)
    return Report(graph=graph, findings=tuple(findings), framework=framework)


def _mlflow_client(tracking_uri: str):
    try:
        from mlflow.tracking import MlflowClient
    except ImportError as exc:
        raise ImportError(
            'MLflow promotion mode requires mlflow; pip install "evgraph[mlflow]"'
        ) from exc
    return MlflowClient(tracking_uri)


def scan(model_card_path: str | Path, approval_path: str | Path, deployment_path: str | Path) -> Report:
    """The Model Card / JSON adapter, run through every discovered Rule, wrapped in a Report.

    Signature is explicit about the three artifacts this adapter expects rather
    than a single generic parameter — APS-Core §1.3 does not standardize an
    adapter's invocation signature, and there is no adapter-dispatch mechanism
    yet (that's future orchestration in `evgraph`, also out of APS-Core's scope).

    Every rule discovered via the "evgraph.rules" entry_point group (§discovery.py)
    is run against the graph, not just rules this package knows about by name —
    this is what lets a third-party rule pack affect scan() output purely by
    being pip installed, with no change to evgraph's source.
    """
    artifacts = ModelCardArtifacts(
        model_card_path=Path(model_card_path),
        approval_path=Path(approval_path),
        deployment_path=Path(deployment_path),
    )
    graph = ModelCardAdapter().scan(artifacts)
    return _evaluate_graph(graph)


def scan_promotion(
    *,
    model_card_path: str | Path | None = None,
    approval_path: str | Path | None = None,
    deployment_path: str | Path | None = None,
    mlflow_tracking_uri: str | None = None,
    mlflow_model_name: str | None = None,
    mlflow_model_version: str | None = None,
) -> Report:
    """Promotion-gate scan: JSON trio via ModelCardAdapter, or MLflow compose.

    Keyword-only entry point for CI promotion gates. JSON-only mode matches ``scan()``
    findings for the same three artifact paths.
    """
    _MSG = "scan_promotion requires either JSON trio only, or MLflow kwargs plus JSON trio"

    json_set = all(p is not None for p in (model_card_path, approval_path, deployment_path))
    mlflow_args = (mlflow_tracking_uri, mlflow_model_name, mlflow_model_version)
    mlflow_any = any(k is not None for k in mlflow_args)
    mlflow_set = all(k is not None for k in mlflow_args)

    if json_set and mlflow_set:
        artifacts = ModelCardArtifacts(
            model_card_path=Path(model_card_path),
            approval_path=Path(approval_path),
            deployment_path=Path(deployment_path),
        )
        card_graph = ModelCardAdapter().scan(artifacts)
        client = _mlflow_client(mlflow_tracking_uri)
        mlflow_graph = MLflowAdapter().scan(
            client,
            MLflowModelSource(registered_model_name=mlflow_model_name, version=mlflow_model_version),
        )
        graph = compose_graphs(
            card_graph,
            mlflow_graph,
            link_model_name=mlflow_model_name,
            link_model_version=str(mlflow_model_version),
        )
        return _evaluate_graph(graph)

    if json_set and not mlflow_any:
        return scan(model_card_path, approval_path, deployment_path)

    raise ValueError(_MSG)


def scan_dataset_manifest(manifest_path: str | Path) -> Report:
    """The dataset-manifest / CSV adapter, run through every discovered Rule, wrapped in a Report.

    A separate function rather than a dispatch branch inside scan(), since
    there is no adapter-selection abstraction yet (Stage 2 explicitly defers
    orchestration across heterogeneous adapters, per APS-Core §1.3).
    """
    artifact = DatasetManifestArtifact(manifest_path=Path(manifest_path))
    graph = DatasetManifestAdapter().scan(artifact)
    return _evaluate_graph(graph)


def scan_release(
    tag: str | None = None,
    *,
    repo: str | None = None,
    since: str | None = None,
    token: str | None = None,
    framework: str | Pack | None = None,
    package_sites: bool = False,
) -> Report:
    """What GitHub recorded about one release: its changes, their reviews and their checks.

    `tag` defaults to the latest release, `repo` ("OWNER/NAME") to the GitHub `origin` remote of the
    current folder, and `since` to the release before `tag`. The token is the first one found of
    `token`, GH_TOKEN, GITHUB_TOKEN and `gh auth token`. Any of them works for a public repository.
    A fine-grained token does not work for a private one.

    `framework` ("NAME", "NAME@VERSION" or a Pack) groups the report by the tasks of that framework. It
    defaults to the installed one; "none", or no installed framework, gives the plain report.

    `package_sites` also reads what PyPI and npm list about the package that pyproject.toml or package.json in the
    top folder names. No token is sent there. It needs a framework.

    The report of a private repository contains private information.
    """
    if isinstance(framework, Pack):
        pack = framework
        check_rules(pack, discover_rules())
    else:
        pack = load_framework(framework)
    if package_sites and pack is None:
        raise ValueError("--package-sites needs a framework")
    if repo is not None:
        parts = repo.split("/")
        if len(parts) != 2 or any(not re.fullmatch(r"[A-Za-z0-9._-]+", p) or p in (".", "..") for p in parts):
            raise ValueError(f"repo must have the form OWNER/NAME, not {repo!r}")
    try:
        if repo is None:
            repo = repo_from_git_remote()
        client = GitHubClient(find_token(token))
    except GitHubError as exc:
        raise AdapterError(ADAPTER_NAME, ADAPTER_VERSION, str(exc)) from exc
    source = GitHubReleaseSource(
        repo=repo, tag=tag, since=since, extended=pack is not None, package_sites=package_sites
    )
    return _evaluate_graph(GitHubReleaseAdapter().scan(client, source), pack)
