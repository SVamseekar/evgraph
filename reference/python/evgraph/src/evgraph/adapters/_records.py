"""Judges what GitHub answered about branch rules, signatures, attestations, security advisories, Dependabot
alerts and updates by a bot. Pure functions."""

from __future__ import annotations

import base64
import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

# Signature states that mean GitHub's own check did not finish, so nothing is known about the signature.
# For a tag, GitHub gives the same words as a reason, in small letters.
_UNCHECKED = frozenset({"GPGVERIFY_UNAVAILABLE", "GPGVERIFY_ERROR", "OCSP_PENDING", "OCSP_ERROR"})

# What may follow the number of a version: 7.1.2-33, 1.0.0-rc.1, 2.5.3.beta2, 2.0.0-5.el8.
_SUFFIX = r"(?:[-+]\d+)?(?:[-+.]?[A-Za-z][\w.+-]*)?"
# The first form is for 7.1.2-33.1. With fewer parts, as in 1.2-1.3, it is more likely a range.
_VERSION = re.compile(rf"\d+(?:\.\d+){{2,}}-\d+\.\d+|\d+(?:\.\d+)+{_SUFFIX}")
# The pieces of a text about versions: a sign that excludes the number behind it, as in "< 1.2" and "> 1.2",
# all that is written together with a number, and the rest.
_PIECES = re.compile(r"(?P<excludes><\s*=?|≤|(?<![-=])>(?!\s*=))|(?<![\w.])v?(?P<number>\d[\w.+*?~…-]*)|\w+|\S")
_WILDCARD = re.compile(r"(?<![A-Za-z])[xX](?![A-Za-z0-9])")  # 1.2.x
# A tag that is a version, perhaps after a name: v1.2.3, 1.2.3, api@1.2.3, curl-8_24_0, 7.1.2-33.
_VERSION_TAG = re.compile(
    r"(?:.*?[^A-Za-z0-9.])??v?"
    # The first form looks ahead, so that a long tag is not taken apart twice at every place.
    rf"(?:(?=[\d._]+-\d+\.\d+$)(\d+(?:[._]\d+){{2,}})(-\d+\.\d+)|(\d+(?:[._]\d+)+)({_SUFFIX}))"
)
_TAG_LENGTH = 300  # a longer tag is skipped

# The states of an alert that was handled. No other alert is asked for.
_HANDLED = ("fixed", "dismissed")

_UPDATERS = {"dependabot": "Dependabot", "renovate": "Renovate"}
_MANIFESTS = frozenset(
    {
        "go.mod",
        "go.sum",
        "package.json",
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "Cargo.toml",
        "Cargo.lock",
        "pyproject.toml",
        "uv.lock",
        "poetry.lock",
        "Pipfile",
        "Pipfile.lock",
        "pdm.lock",
        "Gemfile",
        "Gemfile.lock",
        "composer.json",
        "composer.lock",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
    }
)
_REQUIREMENTS = re.compile(r"requirements[^/]*\.(?:txt|in)")
WORKFLOW_PATH = re.compile(r"\.github/workflows/[^/]+\.ya?ml")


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
    required_checks: tuple[str, ...] = ()  # by name, from both systems
    code_scanning_tools: tuple[str, ...] = ()  # whose results a rule requires
    checks_unclear: bool = False  # GitHub did not say, or these two do not hold, all that a rule requires
    checks_hidden: bool = False  # classic protection was shown, but not which checks it requires


def _count(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("expected a number of approvals")
    return value


def _required_names(active: list[dict], kind: str, field: str, key: str) -> tuple[set[str], bool]:
    """What the rules of this type require, and whether one of them does not say it."""
    rules = [rule.get("parameters", {}) for rule in active if rule["type"] == kind]
    if not all(isinstance(parameters, dict) for parameters in rules):
        raise TypeError("expected the parameters of a rule")
    lists = [parameters[field] for parameters in rules if field in parameters]
    if not all(isinstance(entries, list) for entries in lists):
        raise TypeError("expected a list of what a rule requires")
    return _names(entry[key] for entries in lists for entry in entries), len(lists) < len(rules)


def _names(values: Iterable[object]) -> set[str]:
    names = list(values)
    if not all(isinstance(name, str) for name in names):
        raise TypeError("expected a name")
    return set(names)


def branch_rules(active: list[dict] | None, classic_enabled: bool | None, update_rule: dict | None) -> BranchRules:
    """The rules of a branch, from rulesets and classic protection together.

    `active` holds the rules of the rulesets, or is None if GitHub refused them. `classic_enabled` is
    protection.enabled of the branch, or None if unknown. `update_rule` is GraphQL's refUpdateRule, which is
    null both when there is no classic protection and when it is not shown. A rule of the wrong form raises
    KeyError or TypeError, because it must not pass for one that asks for nothing. Only its parameters may
    be missing, by GitHub's own description, and then the result is unclear. For the required checks it is also
    unclear if a rule requires whole workflows. Classic protection can give null in place of its list of checks.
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
    checks, checks_open = _required_names(active or [], "required_status_checks", "required_status_checks", "context")
    tools, tools_open = _required_names(active or [], "code_scanning", "code_scanning_tools", "tool")
    contexts = [] if update_rule is None else update_rule["requiredStatusCheckContexts"]
    if not (contexts is None or isinstance(contexts, list)):
        raise TypeError("expected a list of required checks")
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
        required_checks=tuple(sorted(checks | _names(contexts or ()))),
        code_scanning_tools=tuple(sorted(tools)),
        checks_unclear=checks_open or tools_open or "workflows" in seen,
        checks_hidden=contexts is None,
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


def _read_versions(text: str | None) -> tuple[tuple[str, ...], bool]:
    """See versions. Also whether the text is unclear: it names something that cannot be compared."""
    found: dict[str, None] = {}  # ordered, without repeats
    unread = excluded = False
    for piece in _PIECES.finditer(text or ""):
        if piece["number"] and not excluded:
            number = piece["number"].rstrip(".+-")  # a sign at the end belongs to the sentence around it
            if _VERSION.fullmatch(number) and not _WILDCARD.search(number):
                found[number] = None
            else:
                unread = unread or "." in number
        excluded = piece["excludes"] is not None
    return tuple(found), unread or (not found and bool(text and text.strip()))


def versions(text: str | None) -> tuple[str, ...]:
    """Every version that a free text such as '2.2.5, 2.3.2' or '>= v3.0.6' names as fixed, each once.

    Only numbers of two or more parts count. A number behind "<", "<=", "≤" or ">" is not a fixed version. One
    that cannot be read whole, such as 1.2.x or 1.2.3_1, is left out and never shortened.
    """
    return _read_versions(text)[0]


def comparable(version: str) -> str:
    """The version without zeros at the end of its number: 1.2.0 is 1.2, and 1.2.0-rc.1 is 1.2-rc.1."""
    number = re.match(r"[\d.]*\d", version)[0]
    parts = number.split(".")
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return ".".join(parts) + version[len(number):]


def fixed_versions(advisory: dict) -> tuple[str, ...]:
    """The versions that a security advisory of a repository names as fixed, for all its packages."""
    items = advisory["vulnerabilities"] or ()
    return tuple(dict.fromkeys(version for item in items for version in versions(item["patched_versions"])))


def tag_versions(tags: Iterable[str]) -> dict[str, str]:
    """The tag of each version as `comparable` gives it, for tags that are a version. The first one is kept."""
    known: dict[str, str] = {}
    for tag in tags:
        found = _VERSION_TAG.fullmatch(tag) if len(tag) <= _TAG_LENGTH else None
        if found:
            number, suffix = (found[1], found[2]) if found[1] else (found[3], found[4])
            number = number if "." in number else number.replace("_", ".")
            known.setdefault(comparable(number + suffix), tag)
    return known


def package_names(advisory: dict) -> set[str]:
    """The packages that a security advisory of a repository names, without those that GitHub cannot be asked about.

    GitHub's database reads a comma as the end of a name, and an "@" after a name as the start of a version.
    """
    packages = [item["package"] for item in advisory["vulnerabilities"] or ()]
    names = [package["name"] for package in packages if package is not None]
    if not all(name is None or isinstance(name, str) for name in names):
        raise TypeError("expected the name of a package")
    stripped = {name.strip() for name in names if name}
    return {name for name in stripped if name and "," not in name and "@" not in name[1:]}


def _all_versions(record: dict, field: str) -> tuple[set[str], bool]:
    """The versions in this field for all packages, as `comparable` gives them, and whether a text is unclear."""
    read = [_read_versions(item[field]) for item in record["vulnerabilities"] or ()]
    return {comparable(version) for found, _ in read for version in found}, any(unclear for _, unclear in read)


def database_says(advisory: dict, entry: dict | None) -> str:
    """How GitHub's reviewed database compares with a security advisory of a repository.

    `entry` is the record of the database, or None if it holds none. The answer is `agrees` (the same severity,
    and a fixed version in common or none named by either), `differs`, `absent`, or `nothing`: the advisory gives
    no severity or no version to compare, or there is no record and it names no package that can be asked about.
    A record can be there without such a package, found by a package of another advisory. A text such as "5.x"
    or "< 1.2" on either side is unclear: it may name a fix, but none that can be compared. Zeros at the end of
    a number do not matter.
    """
    ours, unclear = _all_versions(advisory, "patched_versions")
    named = package_names(advisory)
    if entry is not None and not (entry["severity"] is None or isinstance(entry["severity"], str)):
        raise TypeError("expected a severity")
    if (entry is None and not named) or (unclear and not ours):
        return "nothing"
    if entry is None or entry["withdrawn_at"] is not None:
        return "absent"
    theirs, theirs_unclear = _all_versions(entry, "first_patched_version")
    shared = ours & theirs
    if advisory["severity"] is None or entry["severity"] is None or (theirs and not ours):
        return "nothing"
    if (unclear or theirs_unclear) and not shared:
        return "nothing"
    same_fix = bool(shared) or not (ours or theirs)
    return "agrees" if advisory["severity"] == entry["severity"] and same_fix else "differs"


def handled(alerts: list[dict]) -> dict[str, int]:
    """How many Dependabot alerts are fixed and dismissed.

    Any other state must stop the report. No error holds a value from an alert.
    """
    if not isinstance(alerts, list):
        raise TypeError("expected a list of alerts")
    counts = Counter(alert["state"] for alert in alerts)
    if set(counts) - set(_HANDLED):
        raise ValueError("GitHub sent alerts that were not asked for")
    return {state: counts[state] for state in _HANDLED}


def updater(login: str | None, is_bot: bool) -> str | None:
    """The update bot behind a pull request. A person's account with such a name is no bot."""
    return _UPDATERS.get(login) if is_bot and login else None


def update_kinds(paths: Iterable[str]) -> set[str]:
    """`components`, `workflows`: what the changed files hold, by their names alone."""
    kinds = set()
    for path in paths:
        name = path.rpartition("/")[2]
        if WORKFLOW_PATH.fullmatch(path) or name in ("action.yml", "action.yaml"):
            kinds.add("workflows")
        elif name in _MANIFESTS or _REQUIREMENTS.fullmatch(name):
            kinds.add("components")
    return kinds
