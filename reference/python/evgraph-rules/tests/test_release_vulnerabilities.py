import pytest
from evgraph_core import EvidenceLevel, EvidenceStrength, Outcome, Reason, rule_strength
from evgraph_rules import (
    AdvisoryAgreesWithDatabaseRule,
    AdvisoryPublishedRule,
    DependabotAlertsFixedRule,
    DependabotAlertsHandledRule,
    FixedVersionReleasedRule,
)
from release_graphs import pull, release_graph

MET, NOT_MET, UNKNOWN = Outcome.EXPECTATION_MET, Outcome.EXPECTATION_NOT_MET, Outcome.INCONCLUSIVE
NOT_THERE, NOT_SHOWN = Reason.NOT_THERE, Reason.NOT_ALLOWED_TO_LOOK
REFUSED = {"place": "advisories", "result": "not-allowed", "as_of": "scan"}
ALL_REFUSED = "GitHub did not show evgraph the advisories"
NO_OPEN = ". Evgraph does not show open alerts, whether or not there are any"


def advisory(number, *, severity="high", database="agrees", released=(), fixed_versions=("1.2.0",)):
    return {
        "ghsa_id": f"GHSA-{number}",
        "severity": severity,
        "published_at": "2026-01-10T00:00:00Z",
        "fixed_versions": list(fixed_versions),
        "released": list(released),
        "database": database,
        "as_of": "scan",
    }


def advisories(field, *values):
    """One advisory for each value of the field, numbered from 1."""
    return [advisory(number, **{field: value}) for number, value in enumerate(values, start=1)]


def with_advisories(items, lookup=None):
    lookup = lookup or {"place": "advisories", "result": "looked", "count": len(items), "as_of": "scan"}
    return release_graph([pull()], lookups={"advisories": lookup}, advisories=items)


def with_alerts(fixed=0, dismissed=0, last=None, last_fixed=None):
    found = {"result": "looked", "fixed": fixed, "dismissed": dismissed, "last": last, "last_fixed": last_fixed}
    return release_graph([pull()], lookups={"alerts": {**found, "as_of": "scan"}})


def without_alerts(**more):
    return release_graph([pull()], lookups={"alerts": {"result": "not-allowed", **more, "as_of": "scan"}})


def only(rule_class, graph):
    findings = rule_class().evaluate(graph)
    assert len(findings) == 1
    return findings[0]


def answer(found):
    return found.outcome, found.reason, found.statement


@pytest.mark.parametrize("severities, outcome, reason, statement", [
    (["high"] * 26, MET, None, "26 published advisories, each with a severity"),
    (["high", None, "low"], MET, None, "3 published advisories, 2 of them with a severity"),
    (["high", None], MET, None, "2 published advisories, 1 of them with a severity"),
    (["high"], MET, None, "1 published advisory, with a severity"),
    ([None, None, None], UNKNOWN, None, "3 published advisories, none with a severity"),
    ([None], UNKNOWN, None, "1 published advisory, without a severity"),
    ([], NOT_MET, NOT_THERE, "No published advisory. This does not say whether there were vulnerabilities"),
])
def test_published_advisories(severities, outcome, reason, statement):
    found = only(AdvisoryPublishedRule, with_advisories(advisories("severity", *severities)))
    assert answer(found) == (outcome, reason, statement)


AGREES = "GitHub's reviewed database agrees with {} on severity and, where one is named, on a fixed version"
DIFFERS = "GitHub's reviewed database does not match {} in severity or fixed version: {}"
NOT_COMPARED = "GitHub's reviewed database could not be compared with {}. {}"
UNCLEAR = "the package, the severity or a fixed version is missing or unclear"


@pytest.mark.parametrize("says, expected", [
    (["agrees"], [(MET, None, AGREES.format("1 of 1 published advisory"))]),
    (["agrees"] * 9 + ["absent"] * 16 + ["nothing"], [
        (MET, None, AGREES.format("9 of 26 published advisories")
         + f". It lists no current record of 16 of them under their packages. For 1 of them, {UNCLEAR}")]),
    (["agrees", "absent", "not-allowed", "not-allowed"], [
        (MET, None, AGREES.format("1 of 4 published advisories")
         + ". It lists no current record of 1 of them under its packages"
           ". GitHub did not show evgraph its records of 2 of them")]),
    (["agrees", "differs"], [
        (MET, None, AGREES.format("1 of 2 published advisories")),
        (NOT_MET, None, DIFFERS.format("1 published advisory", "GHSA-2"))]),
    (["differs"], [(NOT_MET, None, DIFFERS.format("1 of 1 published advisory", "GHSA-1"))]),
    (["absent", "differs", "absent", "nothing"], [
        (NOT_MET, None, DIFFERS.format("1 of 4 published advisories", "GHSA-2")
         + f". It lists no current record of 2 of them under their packages. For 1 of them, {UNCLEAR}")]),
    (["differs"] * 5, [
        (NOT_MET, None, DIFFERS.format("5 of 5 published advisories", "GHSA-1, GHSA-2, GHSA-3 and 2 more"))]),
    (["absent"] * 3, [(NOT_MET, NOT_THERE, NOT_COMPARED.format(
        "any of the 3 published advisories", "It lists no current record of any of them under their packages"))]),
    (["absent"], [(NOT_MET, NOT_THERE, NOT_COMPARED.format(
        "the only published advisory", "It lists no current record of the advisory under its packages"))]),
    (["nothing"], [(NOT_MET, NOT_THERE, NOT_COMPARED.format(
        "the only published advisory", f"For the advisory, {UNCLEAR}"))]),
    (["nothing"] * 2, [(NOT_MET, NOT_THERE, NOT_COMPARED.format(
        "any of the 2 published advisories", f"For all of them, {UNCLEAR}"))]),
    (["absent", "nothing", "nothing"], [(NOT_MET, NOT_THERE, NOT_COMPARED.format(
        "any of the 3 published advisories",
        f"It lists no current record of 1 of them under its packages. For 2 of them, {UNCLEAR}"))]),
    (["nothing", "not-allowed"], [(UNKNOWN, NOT_SHOWN, NOT_COMPARED.format(
        "any of the 2 published advisories",
        f"For 1 of them, {UNCLEAR}. GitHub did not show evgraph its records of 1 of them"))]),
    (["not-allowed"], [(UNKNOWN, NOT_SHOWN, NOT_COMPARED.format(
        "the only published advisory", "GitHub did not show evgraph its records of the advisory"))]),
    ([], [(NOT_MET, NOT_THERE, "There is no published advisory to compare")]),
])
def test_the_database_beside_the_advisories(says, expected):
    found = AdvisoryAgreesWithDatabaseRule().evaluate(with_advisories(advisories("database", *says)))
    assert [answer(each) for each in found] == expected


def test_agreement_and_difference_cite_different_advisories():
    graph = with_advisories(advisories("database", "agrees", "differs", "absent"))
    first, second = AdvisoryAgreesWithDatabaseRule().evaluate(graph)
    assert first.cited_node_ids == ("release_v1.1.0", "advisory_GHSA-1", "advisory_GHSA-3")
    assert second.cited_node_ids == ("release_v1.1.0", "advisory_GHSA-2")
    assert first.id != second.id


def test_a_difference_without_an_agreement_cites_all_advisories():
    found = only(AdvisoryAgreesWithDatabaseRule, with_advisories(advisories("database", "absent", "differs")))
    assert found.cited_node_ids == ("release_v1.1.0", "advisory_GHSA-1", "advisory_GHSA-2")


FOUND = "For {}, evgraph found a release on GitHub with the number of a fixed version"
NONE = "Evgraph found no release on GitHub with the number of a fixed version for {}"
READS = "Evgraph compares only numbers of two or more parts, such as 1.2"


@pytest.mark.parametrize("released, outcome, reason, statement", [
    ([["v1.0.0"], ["v1.1.0"], ["v1.0.0", "v1.1.0"]], MET, None,
     f"{FOUND.format('3 of 3 published advisories')}. v1.1.0 has that number for GHSA-2 and GHSA-3"),
    ([["v1.1.0"]] * 5, MET, None,
     f"{FOUND.format('5 of 5 published advisories')}. v1.1.0 has that number for GHSA-1, GHSA-2, GHSA-3 and 2 more"),
    ([["v1.0.0"], []], MET, None, f"{FOUND.format('1 of 2 published advisories')}. {READS}"),
    ([["v1.1.0"], []], MET, None,
     f"{FOUND.format('1 of 2 published advisories')}. v1.1.0 has that number for GHSA-1. {READS}"),
    ([["v1.1.0"]], MET, None, f"{FOUND.format('1 of 1 published advisory')}. v1.1.0 has that number for GHSA-1"),
    ([[], [], []], NOT_MET, NOT_THERE, f"{NONE.format('any of the 3 published advisories')}. {READS}"),
    ([[]], NOT_MET, NOT_THERE, f"{NONE.format('the only published advisory')}. {READS}"),
    ([], NOT_MET, NOT_THERE, "No published advisory"),
])
def test_released_fixed_versions(released, outcome, reason, statement):
    found = only(FixedVersionReleasedRule, with_advisories(advisories("released", *released)))
    assert answer(found) == (outcome, reason, statement)


@pytest.mark.parametrize("fixed, which", [
    ([[]], "the only published advisory"),
    ([[], ["1.2.0"]], "any of the 2 published advisories"),
])
def test_a_fixed_version_that_evgraph_could_not_read_leaves_it_open(fixed, which):
    """A project that names "5" as fixed, and has the tag v5, did release it."""
    found = only(FixedVersionReleasedRule, with_advisories(advisories("fixed_versions", *fixed)))
    assert answer(found) == (UNKNOWN, None, f"{NONE.format(which)}. {READS}")


ADVISORY_RULES = [AdvisoryPublishedRule, AdvisoryAgreesWithDatabaseRule, FixedVersionReleasedRule]


@pytest.mark.parametrize("rule_class", ADVISORY_RULES)
def test_what_a_rule_about_advisories_cites(rule_class):
    refused = only(rule_class, with_advisories([], REFUSED))
    assert answer(refused) == (UNKNOWN, NOT_SHOWN, ALL_REFUSED)
    none = only(rule_class, with_advisories([]))
    assert refused.cited_node_ids == none.cited_node_ids == ("release_v1.1.0", "lookup_advisories")
    some = only(rule_class, with_advisories([advisory(1), advisory(2)]))
    assert some.cited_node_ids == ("release_v1.1.0", "advisory_GHSA-1", "advisory_GHSA-2")


JAN_2, JAN_5 = "2026-01-02T00:00:00Z", "2026-01-05T23:59:59Z"


@pytest.mark.parametrize("graph, outcome, reason, statement", [
    (with_alerts(3, 1, JAN_5, JAN_2), MET, None,
     f"Dependabot alerts: 3 fixed, 1 dismissed; the last was handled on 2026-01-05{NO_OPEN}"),
    (with_alerts(3, 0, JAN_5, JAN_5), MET, None, f"Dependabot alerts: 3 fixed, the last on 2026-01-05{NO_OPEN}"),
    (with_alerts(0, 2, JAN_5), MET, None, f"Dependabot alerts: 2 dismissed, the last on 2026-01-05{NO_OPEN}"),
    (with_alerts(1, 0, JAN_2, JAN_2), MET, None, f"Dependabot alerts: 1 fixed, on 2026-01-02{NO_OPEN}"),
    (with_alerts(0, 1, JAN_2), MET, None, f"Dependabot alerts: 1 dismissed, on 2026-01-02{NO_OPEN}"),
    (with_alerts(3, 1, None, JAN_2), MET, None, f"Dependabot alerts: 3 fixed, 1 dismissed{NO_OPEN}"),
    (with_alerts(1), MET, None, f"Dependabot alerts: 1 fixed{NO_OPEN}"),
    (with_alerts(), NOT_MET, NOT_THERE, f"No Dependabot alert is recorded as fixed or dismissed{NO_OPEN}"),
])
def test_handled_alerts(graph, outcome, reason, statement):
    assert answer(only(DependabotAlertsHandledRule, graph)) == (outcome, reason, statement)


@pytest.mark.parametrize("graph, outcome, reason, statement", [
    # A later dismissal is no fix.
    (with_alerts(3, 1, JAN_5, JAN_2), MET, None, f"Dependabot alerts: 3 fixed, the last on 2026-01-02{NO_OPEN}"),
    (with_alerts(1, 0, JAN_2, JAN_2), MET, None, f"Dependabot alerts: 1 fixed, on 2026-01-02{NO_OPEN}"),
    (with_alerts(3), MET, None, f"Dependabot alerts: 3 fixed{NO_OPEN}"),
    (with_alerts(0, 2, JAN_5), NOT_MET, NOT_THERE, f"No Dependabot alert is recorded as fixed{NO_OPEN}"),
    (with_alerts(), NOT_MET, NOT_THERE, f"No Dependabot alert is recorded as fixed{NO_OPEN}"),
])
def test_fixed_alerts(graph, outcome, reason, statement):
    assert answer(only(DependabotAlertsFixedRule, graph)) == (outcome, reason, statement)


@pytest.mark.parametrize("rule_class", [DependabotAlertsHandledRule, DependabotAlertsFixedRule])
@pytest.mark.parametrize("more, end", [
    ({}, ""),
    ({"optional_permission": "vulnerability-alerts: read"},
     ", for which the token needs the optional permission vulnerability-alerts: read"),
])
def test_alerts_that_are_not_shown(rule_class, more, end):
    found = only(rule_class, without_alerts(**more))
    assert answer(found) == (UNKNOWN, NOT_SHOWN, f"GitHub did not show evgraph the Dependabot alerts{end}")
    assert found.cited_node_ids == ("release_v1.1.0", "lookup_alerts")


R, X, F = EvidenceStrength.RECORDED_BY_PLATFORM, EvidenceStrength.CROSS_CHECKED, EvidenceStrength.FOUND_ONLY


@pytest.mark.parametrize("rule_id, rule_class, place, strength", [
    ("advisory-published", AdvisoryPublishedRule, "advisories", F),
    ("advisory-agrees-with-database", AdvisoryAgreesWithDatabaseRule, "advisories", X),
    ("fixed-version-released", FixedVersionReleasedRule, "advisories", R),
    ("dependabot-alerts-handled", DependabotAlertsHandledRule, "alerts", R),
    ("dependabot-alerts-fixed", DependabotAlertsFixedRule, "alerts", R),
])
def test_rule_identity_and_silence_without_its_lookup(rule_id, rule_class, place, strength):
    rule = rule_class()
    assert (rule.id, rule.reasoning_class) == (rule_id, EvidenceLevel.CONSISTENCY)
    assert rule_strength(rule) == strength
    others = {name: "not-allowed" for name in ("advisories", "alerts", "updates") if name != place}
    assert rule.evaluate(release_graph([pull()], lookups=others)) == []
