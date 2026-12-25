"""Rules about the settings of a repository: its branch, tag and environment rules, and private reporting.

Each rule speaks only when the adapter recorded its lookup. The settings are
those of the day of the scan, which may differ from those at the release. Who
may bypass a rule is not visible.
"""

from __future__ import annotations

from evgraph_rules._release_graph import Answer, LookupRule, left_open, listed, met, not_shown, not_there

_TAG_LIMITS = (("UPDATE", "no update"), ("DELETION", "no deletion"), ("NON_FAST_FORWARD", "no force push"))
_ENVIRONMENT_RULES = {
    "required_reviewers": "required reviewers",
    "wait_timer": "wait timer",
    "branch_policy": "limit on branches or tags",
}


def _approvals(count: int) -> str:
    return f"{count} approval{'' if count == 1 else 's'} before a merge"


def _in_some_cases_only(branch: str) -> Answer:
    """No reason: evgraph saw the rule, and it asks for an approval of some changes but not of all."""
    return left_open(f"A rule on the branch {branch} asks for an approval in certain cases only")


def _rules_not_all_shown(branch: str, question: str) -> Answer:
    return not_shown(f"Branch {branch}: GitHub did not show evgraph all rules, so it could not tell whether {question}")


class ApprovalRequiredByBranchRule(LookupRule):
    """A rule of the branch asks for an approval before every merge.

    It does not show that every change was approved: who may bypass the rule is
    not visible, and the settings are those of today.
    """

    id = "approval-required-by-branch-rule"
    name = "The branch asks for an approval"
    place = "branch-rules"

    def _answer(self, found: dict, tag: str) -> Answer:
        branch = found["branch"]
        if found["approvals"]:
            return met(f"A rule on the branch {branch} asks for {_approvals(found['approvals'])}")
        if found["approval_in_some_cases"]:
            return _in_some_cases_only(branch)
        if found["result"] == "not-allowed":
            return _rules_not_all_shown(branch, "an approval is required")
        return not_there(f"No rule on the branch {branch} asks for an approval before a merge")


class CodeOwnerReviewRequiredByBranchRule(LookupRule):
    """A rule of the branch asks for a review by a code owner.

    It does not show that any file has a code owner, or that owners reviewed:
    who may bypass the rule is not visible, and the settings are those of today.
    """

    id = "code-owner-review-required-by-branch-rule"
    name = "The branch asks for a review by a code owner"
    place = "branch-rules"

    def _answer(self, found: dict, tag: str) -> Answer:
        branch = found["branch"]
        if found["code_owners"]:
            return met(f"A rule on the branch {branch} asks for a review by a code owner")
        if found["result"] == "not-allowed":
            return _rules_not_all_shown(branch, "a review by a code owner is required")
        return not_there(f"No rule on the branch {branch} asks for a review by a code owner")


class BranchRuleLimitsChangesRule(LookupRule):
    """Rules of the branch limit how it can be changed.

    Other kinds of rules, such as required status checks, are not judged. Who
    may bypass a rule is not visible, and the settings are those of today.
    """

    id = "branch-rule-limits-changes"
    name = "Rules limit how the branch can be changed"
    place = "branch-rules"

    def _answer(self, found: dict, tag: str) -> Answer:
        branch = found["branch"]
        limits = []
        if found["approvals"]:
            limits.append(_approvals(found["approvals"]))
        elif found["pull_request"]:
            limits.append("changes only by pull request")
        elif found["code_owners"]:
            limits.append("a review by a code owner for files that have one")
        if found["blocks_force_push"]:
            limits.append("no force push")
        if found["blocks_deletion"]:
            limits.append("no deletion")
        if limits:
            return met(f"Rules on the branch {branch}: {', '.join(limits)}")
        if found["approval_in_some_cases"]:
            return _in_some_cases_only(branch)
        if found["result"] == "not-allowed":
            return _rules_not_all_shown(branch, "changes are limited")
        return not_there(f"No rule on the branch {branch} asks for an approval, or blocks a force push or deletion")


class TagRuleLimitsChangesRule(LookupRule):
    """Rules of the release tag block its update, its deletion or a force push.

    It does not show that the tag was never moved: who may bypass a rule is not
    visible, and the settings are those of today.
    """

    id = "tag-rule-limits-changes"
    name = "Rules limit how the release tag can be changed"
    place = "tag-rules"

    def _answer(self, found: dict, tag: str) -> Answer:
        if found["result"] == "not-allowed":
            return not_shown(f"Evgraph could not tell whether a rule applies to the tag {tag}")
        limits = [words for kind, words in _TAG_LIMITS if kind in found["types"]]
        if limits:
            return met(f"Rules on the tag {tag}: {', '.join(limits)}")
        if found["types"]:
            return not_there(f"No rule on the tag {tag} blocks its update, its deletion or a force push")
        return not_there("No rule on tags in this repository")


class EnvironmentHasProtectionRulesRule(LookupRule):
    """At least one deployment environment has a protection rule.

    It does not show that the release was deployed through that environment.
    Protection rules of GitHub Apps are not in the answer that evgraph reads, so
    it does not see them. Who may bypass a rule is not visible, and the settings
    are those of today.
    """

    id = "environment-has-protection-rules"
    name = "A deployment environment has protection rules"
    place = "environments"

    def _answer(self, found: dict, tag: str) -> Answer:
        if found["result"] == "not-allowed":
            return not_shown("GitHub did not show evgraph the deployment environments")
        count, protected = found["count"], found["protected"]
        if not count:
            return not_there("The repository has no deployment environments")
        if not protected:
            if count == 1:
                return not_there(
                    "The only deployment environment has no required reviewers, wait timer or limit on branches or tags"
                )
            return not_there(
                f"None of the {count} deployment environments has required reviewers, a wait timer "
                "or a limit on branches or tags"
            )
        names = []
        for name, kinds in protected:
            words = dict.fromkeys(_ENVIRONMENT_RULES.get(kind, "another rule") for kind in kinds)
            names.append(f"{name} ({', '.join(words)})")
        return met(
            f"{len(protected)} of {count} deployment environment{'' if count == 1 else 's'} "
            f"{'has' if len(protected) == 1 else 'have'} protection rules: {listed(names)}"
        )


class PrivateReportingEnabledRule(LookupRule):
    """Private vulnerability reporting is switched on.

    It does not show that anyone reads or answers the reports, and the setting
    is that of today.
    """

    id = "private-reporting-enabled"
    name = "Private vulnerability reporting is switched on"
    place = "private-reporting"

    def _answer(self, found: dict, tag: str) -> Answer:
        if found["result"] == "not-allowed":
            return not_shown("GitHub did not show evgraph whether private vulnerability reporting is switched on")
        if found["enabled"]:
            return met("Private vulnerability reporting is switched on")
        return not_there("Private vulnerability reporting is switched off")
