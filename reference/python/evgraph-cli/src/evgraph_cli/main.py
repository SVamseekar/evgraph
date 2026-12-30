"""Thin CLI wrapper over the evgraph Python API.

Per docs/ARCHITECTURE.md's Developer First principle: this module contains no
logic that doesn't already exist in `evgraph`. Each subcommand does argument
parsing and output-format selection only; scanning and reporting are entirely
delegated to `evgraph.scan`/`evgraph.scan_promotion`/`evgraph.scan_dataset_manifest`/
`evgraph.scan_release`/`evgraph.load_framework`/`evgraph.evaluate_gate`/`Report`.
"""

from __future__ import annotations

import argparse
import sys
from importlib.metadata import PackageNotFoundError, version

from evgraph import evaluate_gate, load_framework, scan, scan_dataset_manifest, scan_promotion, scan_release
from evgraph._text import one_line
from evgraph.discovery import check_rule_ids
from evgraph.report import FORMAT_MESSAGE
from evgraph_core import AdapterError

_FORMAT_TO_METHOD = {
    "json": "to_json",
    "markdown": "to_markdown",
    "sarif": "to_sarif",
    "oscal": "to_oscal_assessment_results",
}
_MAX_GATE_REASONS = 5


def _print_report(report, output_format: str, ignored: frozenset[str]) -> None:
    if output_format == "text":
        output = report.to_text(ignored=ignored)
    else:
        output = getattr(report, _FORMAT_TO_METHOD[output_format])()
    if hasattr(sys.stdout, "reconfigure"):
        # A character the terminal cannot show is escaped; a crash would look like a failed gate.
        sys.stdout.reconfigure(errors="backslashreplace")
    print(output)


def _print_gate_reasons(reasons: tuple[str, ...]) -> None:
    lines = [one_line(reason) for reason in reasons[:_MAX_GATE_REASONS]]
    if len(reasons) > _MAX_GATE_REASONS:
        lines.append(f"and {len(reasons) - _MAX_GATE_REASONS} more")
    for line in lines:
        print(f"evgraph: gate: {line}", file=sys.stderr)


def _add_format_argument(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "--format",
        choices=sorted(_FORMAT_TO_METHOD),
        default="json",
        help="Output format (default: json)",
    )


def _add_gate_arguments(subparser: argparse.ArgumentParser, gate_note: str = "") -> None:
    subparser.add_argument(
        "--gate",
        action="store_true",
        help="Return exit code 1 when gate findings should fail a pipeline." + gate_note,
    )
    subparser.add_argument(
        "--strict",
        action="store_true",
        help="With --gate, also fail on inconclusive findings.",
    )


def _add_release_parser(subparsers) -> None:
    release_parser = subparsers.add_parser(
        "release",
        help="Report what GitHub recorded about one release: changes, reviews and checks.",
        description="Report what GitHub recorded about one release: changes, reviews and checks. Reads "
        "GitHub only, unless --package-sites is given. Needs a GitHub token: GH_TOKEN, GITHUB_TOKEN or "
        "`gh auth login`. Any GitHub token works for a public repository. For a private one, run "
        "evgraph in GitHub Actions with read permissions, or use `gh auth login`, which can also write. "
        "Fine-grained tokens do not work there, because GitHub does not let them read checks.",
    )
    release_parser.add_argument("tag", nargs="?", help="Release tag (default: the latest release)")
    release_parser.add_argument(
        "--repo", metavar="OWNER/NAME", help="GitHub repository (default: the origin remote of this folder)"
    )
    release_parser.add_argument(
        "--since", metavar="TAG", help="Compare with this tag (default: the release before)"
    )
    release_parser.add_argument(
        "--format",
        choices=sorted([*_FORMAT_TO_METHOD, "text"]),
        default="text",
        help="Output format (default: text)",
    )
    release_parser.add_argument(
        "--framework",
        metavar="NAME",
        help="Report by framework: NAME, NAME@VERSION, or none (default: the installed one)",
    )
    release_parser.add_argument(
        "--package-sites",
        action="store_true",
        help="With a framework, also ask PyPI and npm which repository their provenance names, for the package in "
        "pyproject.toml or package.json in the top folder. This sends the name and version of the package to "
        "pypi.org or registry.npmjs.org, also for a private repository. No GitHub token is sent there.",
    )
    _add_gate_arguments(
        release_parser,
        " With a framework, it also fails when a document or file was not found, or when a rule about security "
        "tools, settings, signatures, attestations, advisories or handled alerts, or one that compares documents, "
        "checksum files, SBOM files, code owners or packages with other records, is not met, which is so for nearly "
        "every release: leave rules out with --ignore RULE_ID, or use --framework none. With --strict, the rule "
        "package-site-names-repository also fails if --package-sites is not given.",
    )
    release_parser.add_argument(
        "--ignore",
        action="append",
        default=[],
        metavar="RULE_ID",
        help="With --gate, leave this rule out of the decision. Repeat for more rules.",
    )


def _cli_version() -> str:
    try:
        return version("evgraph-cli")
    except PackageNotFoundError:
        return "unknown"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="evgraph")
    parser.add_argument("--version", action="version", version=f"%(prog)s {_cli_version()}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan_parser = subparsers.add_parser(
        "scan", help="Scan a Model Card, approval record, and deployment record."
    )
    scan_parser.add_argument("model_card_path")
    scan_parser.add_argument("approval_path")
    scan_parser.add_argument("deployment_path")
    _add_format_argument(scan_parser)
    _add_gate_arguments(scan_parser)

    dataset_parser = subparsers.add_parser(
        "scan-dataset-manifest", help="Scan a dataset manifest CSV."
    )
    dataset_parser.add_argument("manifest_path")
    _add_format_argument(dataset_parser)
    _add_gate_arguments(dataset_parser)

    promotion_parser = subparsers.add_parser(
        "scan-promotion",
        help="Scan promotion evidence (JSON trio and/or MLflow).",
    )
    promotion_parser.add_argument("--model-card", dest="model_card_path")
    promotion_parser.add_argument("--approval", dest="approval_path")
    promotion_parser.add_argument("--deployment", dest="deployment_path")
    promotion_parser.add_argument("--mlflow-uri", dest="mlflow_tracking_uri")
    promotion_parser.add_argument("--model-name", dest="mlflow_model_name")
    promotion_parser.add_argument("--model-version", dest="mlflow_model_version")
    _add_format_argument(promotion_parser)
    _add_gate_arguments(promotion_parser)

    _add_release_parser(subparsers)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.strict and not args.gate:
        print("evgraph: error: --strict requires --gate", file=sys.stderr)
        return 2
    ignored = frozenset(getattr(args, "ignore", ()))
    if ignored and not args.gate:
        print("evgraph: error: --ignore requires --gate", file=sys.stderr)
        return 2

    try:
        check_rule_ids(ignored)
        if args.command == "scan":
            report = scan(args.model_card_path, args.approval_path, args.deployment_path)
        elif args.command == "scan-dataset-manifest":
            report = scan_dataset_manifest(args.manifest_path)
        elif args.command == "scan-promotion":
            report = scan_promotion(
                model_card_path=args.model_card_path,
                approval_path=args.approval_path,
                deployment_path=args.deployment_path,
                mlflow_tracking_uri=args.mlflow_tracking_uri,
                mlflow_model_name=args.mlflow_model_name,
                mlflow_model_version=args.mlflow_model_version,
            )
        elif args.command == "release":
            pack = load_framework(args.framework)
            if pack is not None and args.format != "text":
                raise ValueError(FORMAT_MESSAGE)
            report = scan_release(
                args.tag, repo=args.repo, since=args.since, framework=pack or "none",
                package_sites=args.package_sites,
            )
        else:
            parser.error(f"unknown command: {args.command}")
            return 2
    except (AdapterError, ValueError, ImportError) as exc:
        print(f"evgraph: error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # exit 1 is reserved for a failed gate
        print(f"evgraph: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    _print_report(report, args.format, ignored)
    if ignored:
        print(f"evgraph: ignored by the gate: {', '.join(sorted(ignored))}", file=sys.stderr)
    if args.gate:
        gate = evaluate_gate(report, fail_on_inconclusive=args.strict, ignore=ignored)
        if gate.should_fail and report.framework is not None:
            # This report need not show the findings that failed the gate.
            _print_gate_reasons(gate.reasons)
        return 1 if gate.should_fail else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
