"""Judges what GitHub answered about branch rules, signatures and attestations. Pure functions."""

from __future__ import annotations

import base64
import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

# Signature states that mean GitHub's own check did not finish, so nothing is known about the signature.
_UNCHECKED = frozenset({"GPGVERIFY_UNAVAILABLE", "GPGVERIFY_ERROR", "OCSP_PENDING", "OCSP_ERROR"})


def busiest_branch(bases: Iterable[str], default: str) -> str:
    """The branch that most pull requests of the release were merged into. The default branch wins a tie."""
    counts = Counter(bases)
    return min(counts, key=lambda name: (-counts[name], name != default, name)) if counts else default


@dataclass(frozen=True)
class BranchRules:
    """What the rules of a branch ask for. Where several rules apply, the strictest one wins."""

    complete: bool  # both systems of rules, rulesets and classic protection, were readable
    approvals: int = 0
    code_owners: bool = False
    pull_request: bool = False  # changes only by pull request; known from rulesets only
    blocks_force_push: bool = False
    blocks_deletion: bool = False
    # For certain files, by a code owner, or of the last push. Tells more than `approvals` only if that is 0.
    approval_in_some_cases: bool = False


def branch_rules(active: list[dict] | None, classic_enabled: bool | None, update_rule: dict | None) -> BranchRules:
    """The rules of a branch, from rulesets and classic protection together.

    `active` holds the rules of the rulesets, or is None if GitHub refused them. `classic_enabled` is
    protection.enabled of the branch, or None if unknown. `update_rule` is GraphQL's refUpdateRule, which is
    null both when there is no classic protection and when it is not shown.
    """
    seen = {rule["type"] for rule in active or ()}
    asked = [rule.get("parameters") or {} for rule in active or () if rule["type"] == "pull_request"]
    classic = update_rule or {}
    counts = [parameters.get("required_approving_review_count") or 0 for parameters in asked]
    counts.append(classic.get("requiredApprovingReviewCount") or 0)
    code_owners = (
        any(parameters.get("require_code_owner_review") is True for parameters in asked)
        or classic.get("requiresCodeOwnerReviews") is True
    )
    return BranchRules(
        complete=active is not None and (classic_enabled is False or update_rule is not None),
        approvals=max(counts),
        code_owners=code_owners,
        pull_request=bool(seen & {"pull_request", "merge_queue"}),
        # "update" lets nobody change the branch without a bypass, so a force push is blocked too.
        blocks_force_push=bool(seen & {"non_fast_forward", "update"}) or classic.get("allowsForcePushes") is False,
        blocks_deletion="deletion" in seen or classic.get("allowsDeletions") is False,
        approval_in_some_cases=code_owners
        or any(parameters.get("require_last_push_approval") is True for parameters in asked)
        or any(
            (reviewer.get("minimum_approvals") or 0) > 0
            for parameters in asked
            for reviewer in parameters.get("required_reviewers") or ()
        ),
    )


def attestation_type(attestation: dict) -> str | None:
    """"release", "provenance", "sbom" or "other"; None if GitHub did not send content that can be read."""
    bundle = attestation.get("bundle")
    if not bundle:
        return None
    try:
        predicate = json.loads(base64.b64decode(bundle["dsseEnvelope"]["payload"]))["predicateType"]
    except (KeyError, TypeError, ValueError, RecursionError):  # the content was written by whoever attested
        return None
    if not isinstance(predicate, str):
        return None
    if predicate.startswith("https://in-toto.io/attestation/release/"):
        return "release"
    if predicate.startswith("https://slsa.dev/provenance/"):
        return "provenance"
    if predicate.startswith(("https://spdx.dev/Document", "https://cyclonedx.org/bom")):
        return "sbom"
    return "other"


def signature_kind(signature: dict | None) -> str:
    """What GraphQL's signature of a commit shows.

    "person" or "github" for a verified signature, by who made it. "none" without a signature. "unverified"
    if GitHub could not verify it, "unchecked" if GitHub's check failed or is still pending.
    """
    if signature is None or signature["state"] == "UNSIGNED":
        return "none"
    if signature["isValid"]:
        return "github" if signature["wasSignedByGitHub"] else "person"
    return "unchecked" if signature["state"] in _UNCHECKED else "unverified"
