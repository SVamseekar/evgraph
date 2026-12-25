"""Judges what GitHub answered about branch rules, signatures and attestations. Pure functions."""

from __future__ import annotations

import base64
import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

# Signature states that mean GitHub's own check did not finish, so nothing is known about the signature.
# For a tag, GitHub gives the same words as a reason, in small letters.
_UNCHECKED = frozenset({"GPGVERIFY_UNAVAILABLE", "GPGVERIFY_ERROR", "OCSP_PENDING", "OCSP_ERROR"})


def busiest_branch(bases: Iterable[str], default: str) -> str:
    """The branch that most pull requests of the release were merged into. The default branch wins a tie."""
    counts = Counter(bases)
    return min(counts, key=lambda name: (-counts[name], name != default, name)) if counts else default


@dataclass(frozen=True)
class BranchRules:
    """What the rules of a branch ask for. Where several rules apply, the strictest one wins."""

    complete: bool  # both systems of rules, rulesets and classic protection, were readable
    unclear: bool = False  # GitHub did not say what a rule about pull requests asks for
    approvals: int = 0
    code_owners: bool = False
    # Changes only by pull request. None: could not tell, as GitHub does not say it for classic protection.
    pull_request: bool | None = None
    blocks_force_push: bool = False
    blocks_deletion: bool = False
    # For certain files, by a code owner, or of the last push. Tells more than `approvals` only if that is 0.
    approval_in_some_cases: bool = False


def _count(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("expected a number of approvals")
    return value


def branch_rules(active: list[dict] | None, classic_enabled: bool | None, update_rule: dict | None) -> BranchRules:
    """The rules of a branch, from rulesets and classic protection together.

    `active` holds the rules of the rulesets, or is None if GitHub refused them. `classic_enabled` is
    protection.enabled of the branch, or None if unknown. `update_rule` is GraphQL's refUpdateRule, which is
    null both when there is no classic protection and when it is not shown. A rule of the wrong form raises
    KeyError or TypeError, because it must not pass for one that asks for nothing. Only its parameters may
    be missing, by GitHub's own description, and then the result is unclear.
    """
    seen = {rule["type"] for rule in active or ()}
    pull_request_rules = [rule for rule in active or () if rule["type"] == "pull_request"]
    asked = [rule["parameters"] for rule in pull_request_rules if "parameters" in rule]
    classic = update_rule or {}
    counts = [0, *(_count(parameters["required_approving_review_count"]) for parameters in asked)]
    if update_rule is not None and update_rule["requiredApprovingReviewCount"] is not None:
        counts.append(_count(update_rule["requiredApprovingReviewCount"]))
    by_pull_request = bool(seen & {"pull_request", "merge_queue"})
    code_owners = (
        any(parameters.get("require_code_owner_review") is True for parameters in asked)
        or classic.get("requiresCodeOwnerReviews") is True
    )
    return BranchRules(
        complete=active is not None and (classic_enabled is False or update_rule is not None),
        unclear=len(asked) < len(pull_request_rules),
        approvals=max(counts),
        code_owners=code_owners,
        pull_request=by_pull_request or (False if active is not None and classic_enabled is False else None),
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


def tag_signature_kind(verification: dict | None) -> str:
    """What GitHub's check of an annotated tag shows.

    "verified", "unsigned", "unverified" if GitHub could not verify the signature, "unchecked" if its check
    failed or is still pending, or "not-said".
    """
    verified = None if verification is None else verification.get("verified")
    reason = None if verification is None else verification.get("reason")
    if verified is True:
        return "verified"
    # Without a reason the tag can be unsigned, or have a signature that GitHub could not verify.
    if verified is not False or not isinstance(reason, str):
        return "not-said"
    if reason == "unsigned":
        return "unsigned"
    return "unchecked" if reason.upper() in _UNCHECKED else "unverified"
