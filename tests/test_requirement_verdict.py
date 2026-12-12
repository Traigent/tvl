"""RFC 0014: the Requirement verdict, exact bounds, pass chances and the report rows."""

from __future__ import annotations

import itertools
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from tvl.promotion_monitor import evaluate_promotion_monitor
from tvl.realizations import analyze_realizations
from tvl.requirement_verdict import (
    chances_text,
    fmt_chance,
    fmt_tenths,
    gate_table,
    join_requirement_verdicts,
    lint_verdict,
    lower_bound_tenths,
    met_set,
    monitor_answer,
    monitor_report,
    pass_chance,
    requirement_verdict,
    upper_bound_tenths,
)
from tvl.yaml_safe import safe_load

ROOT = Path(__file__).resolve().parents[1]
FULL = ROOT / "spec/examples/realizations-1.8/02-release-requirements-realized.tvl.yml"
SHORT = ROOT / "spec/examples/realizations-1.8/01-release-requirements.tvl.yml"


def rate(theta: Any = 0.1, confidence: Any = 0.95, budget: Any = 0.05, min_samples: Optional[int] = None):
    req = {"name": "Q", "kind": "rate_bound", "max_rate": theta}
    decision: Dict[str, Any] = {"confidence": confidence, "false_alarm_budget": budget}
    if min_samples is not None:
        decision["min_samples"] = min_samples
    return req, {"name": "Q_gate", "requirement": "Q", "phase": "promotion", "decision": decision}


def minimum_of(theta: Any, confidence: Any, min_samples: int = 1) -> int:
    from tvl.realizations import _monitor_minimum

    req, mon = rate(theta, confidence, min_samples=min_samples)
    return _monitor_minimum(req, mon)  # type: ignore[return-value]


def verdict_of(req, mon, n: int, k: int, complete: bool = True) -> str:
    answer = monitor_answer(req, mon, n, k, complete)
    return requirement_verdict(answer, n, _min(req, mon))


def _min(req, mon) -> Optional[int]:
    from tvl.requirement_verdict import monitor_minimum

    return monitor_minimum(req, mon)


def bounds(n: int, k: int, confidence=Fraction(95, 100), budget=Fraction(5, 100)):
    return fmt_tenths(upper_bound_tenths(n, k, confidence)), fmt_tenths(lower_bound_tenths(n, k, budget))


# --- section 7 rows: rate cases at theta 0.10, c 0.95, alpha 0.05, m 1 ---------------------


@pytest.mark.parametrize(
    "n,k,verdict,upper,lower",
    [
        (29, 0, "met", "9.9%", "0.0%"),
        (29, 1, "not_shown", "15.4%", "0.1%"),
        (14, 0, "design_too_small", "19.3%", "0.0%"),
        (14, 4, "not_met", "54.1%", "10.4%"),  # breach outranks "too small"
        (40, 8, "not_met", "33.3%", "10.3%"),
        (10, 1, "design_too_small", "39.5%", "0.5%"),
    ],
)
def test_rate_cases(n, k, verdict, upper, lower):
    req, mon = rate()
    assert verdict_of(req, mon, n, k) == verdict
    assert bounds(n, k) == (upper, lower)


def test_breach_is_checked_before_met():
    req, mon = rate(0.2, 0.02, 0.5)
    assert monitor_answer(req, mon, 2, 1)["verdict"] == "BREACHED"
    assert verdict_of(req, mon, 2, 1) == "not_met"
    chance = pass_chance(req, mon, 2, Fraction(1, 5))
    assert fmt_chance(chance, Fraction(1, 5)) == "64.0%@20%"
    assert fmt_chance(Fraction(24, 25), Fraction(1, 5)) == "96.0%@20%"  # what the lower-tail test alone would claim
    assert met_set(req, mon, 2) == (0,)


def test_min_samples_decides_before_the_bounds():
    req, mon = rate(min_samples=20)
    answer = monitor_answer(req, mon, 14, 4)
    assert (answer["verdict"], answer["reason"]) == ("UNKNOWN", "insufficient")
    assert verdict_of(req, mon, 14, 4) == "design_too_small"
    assert bounds(14, 4)[1] == "10.4%"  # the lower bound is above the limit and is not used
    assert met_set(req, mon, 14) == ()
    assert chances_text(req, mon, 14) == ("0.0%@5%", "0.0%@10%")


def test_a_printed_bound_can_equal_the_limit_and_still_be_met():
    req, mon = rate(0.1, 0.80)
    assert verdict_of(req, mon, 29, 1) == "met"
    assert bounds(29, 1, Fraction(80, 100))[0] == "10.0%"


# --- aggregate, zero_tolerance, engine_required -----------------------------------------------


def module() -> Dict[str, Any]:
    return safe_load(FULL.read_text())


def pick(doc, key: str, name: str) -> Dict[str, Any]:
    return next(x for x in doc[key] if x["name"] == name)


def test_aggregate_with_no_units_is_design_too_small():
    doc = module()
    answer = evaluate_promotion_monitor(pick(doc, "requirements", "R6"), pick(doc, "monitors", "R6_gate"), {"n": 0, "sum": "0", "complete": True})
    assert (answer["verdict"], answer["reason"]) == ("UNKNOWN", "insufficient")
    assert requirement_verdict(answer, 0, None) == "design_too_small"


def test_aggregate_with_a_malformed_sum_is_a_precision_limit():
    doc = module()
    answer = evaluate_promotion_monitor(pick(doc, "requirements", "R6"), pick(doc, "monitors", "R6_gate"), {"n": 40, "sum": "1.9x", "complete": True})
    assert requirement_verdict(answer, 40, None) == "NoDecision(aggregate_precision_limit)"


@pytest.mark.parametrize("n,k,verdict", [(12, 0, "met"), (11, 0, "design_too_small"), (12, 1, "not_met")])
def test_zero_tolerance_with_min_samples_12(n, k, verdict):
    doc = module()
    req, mon = pick(doc, "requirements", "R4"), pick(doc, "monitors", "R4_gate")
    assert verdict_of(req, mon, n, k) == verdict


def test_zero_tolerance_incomplete_is_no_decision():
    doc = module()
    req, mon = pick(doc, "requirements", "R4"), pick(doc, "monitors", "R4_gate")
    assert verdict_of(req, mon, 12, 0, complete=False) == "NoDecision(incomplete)"


def test_unresolved_units_are_engine_required_whatever_the_size():
    req, mon = rate()
    answer = evaluate_promotion_monitor(req, mon, {"n": 5, "k": 0, "pl": 0, "u": 1, "complete": True})
    assert requirement_verdict(answer, 5, 29) == "NoDecision(engine_required)"


def test_every_answer_has_exactly_one_value():
    cases = [
        ({"verdict": "MET", "reason": None}, "met"),
        ({"verdict": "BREACHED", "reason": None}, "not_met"),
        ({"verdict": "UNKNOWN", "reason": "engine_required"}, "NoDecision(engine_required)"),
        ({"verdict": "UNKNOWN", "reason": "incomplete"}, "NoDecision(incomplete)"),
        ({"verdict": "UNKNOWN", "reason": "insufficient"}, "design_too_small"),
        ({"verdict": "UNKNOWN", "reason": "aggregate_precision_limit"}, "NoDecision(aggregate_precision_limit)"),
    ]
    for answer, expected in cases:
        assert requirement_verdict(answer, 40, 29) == expected
    inconclusive = {"verdict": "UNKNOWN", "reason": "inconclusive"}
    assert requirement_verdict(inconclusive, 28, 29) == "design_too_small"
    assert requirement_verdict(inconclusive, 29, 29) == "not_shown"
    assert lint_verdict(14, 29) == "design_too_small" and lint_verdict(29, 29) == "not_shown"


# --- several monitors ---------------------------------------------------------------------------


def two_monitors():
    req, mon80 = rate(0.1, 0.80)
    _, mon95 = rate(0.1, 0.95)
    mon80["name"], mon95["name"] = "gate_80", "gate_95"
    return req, mon80, mon95


def test_two_monitors_at_n_29_with_one_failure():
    req, m80, m95 = two_monitors()
    rows = [verdict_of(req, m80, 29, 1), verdict_of(req, m95, 29, 1)]
    assert rows == ["met", "not_shown"]
    assert join_requirement_verdicts(rows) == "not_shown"
    from tvl.requirement_verdict import joint_chances_text

    assert joint_chances_text(req, [m80, m95], 29) == ("22.6%@5%", "4.7%@10%")


def test_join_of_a_breach_and_an_incomplete_monitor_is_not_met():
    assert join_requirement_verdicts(["NoDecision(incomplete)", "not_met"]) == "not_met"
    assert join_requirement_verdicts(["not_shown", "design_too_small", "NoDecision(incomplete)"]) == "NoDecision(incomplete)"
    assert join_requirement_verdicts(["not_shown", "design_too_small"]) == "design_too_small"
    assert join_requirement_verdicts(["met", "met"]) == "met"


def test_gate_table_has_a_star_row_and_the_per_monitor_fields():
    req, m80, m95 = two_monitors()
    doc = {"requirements": [req], "monitors": [m80, m95]}
    evidence = {}
    for mon in (m80, m95):
        result = monitor_answer(req, mon, 29, 1)
        result.update(monitor_report(req, mon, result))
        evidence[mon["name"]] = result
    assert evidence["gate_80"]["requirement_verdict"] == "met" and evidence["gate_95"]["requirement_verdict"] == "not_shown"
    assert evidence["gate_95"]["upper_bound"] == "15.4%" and evidence["gate_95"]["lower_bound"] == "0.1%"
    assert evidence["gate_95"]["minimum"] == "29" and evidence["gate_80"]["minimum"] == "16"
    lines = [line.split() for line in gate_table(doc, evidence).splitlines()]
    assert lines[3] == ["Q", "*", "true", "29", "1", "10.0%", "-", "-", "29", "22.6%@5%", "4.7%@10%", "not_shown"]


# --- pass chances ---------------------------------------------------------------------------------


@pytest.mark.parametrize("n,good,limit", [(29, "22.6%@5%", "4.7%@10%"), (179, "81.3%@5%", "4.9%@10%"), (14, "0.0%@5%", "0.0%@10%")])
def test_pass_chance_at_the_two_stated_rates(n, good, limit):
    req, mon = rate()
    assert chances_text(req, mon, n) == (good, limit)


def test_pass_chance_at_the_limit_never_exceeds_one_minus_confidence():
    req, mon = rate()
    for n in range(1, 120):
        assert pass_chance(req, mon, n, Fraction(1, 10)) <= Fraction(5, 100)


def test_zero_tolerance_chances_use_one_and_five_percent():
    doc = module()
    req, mon = pick(doc, "requirements", "R4"), pick(doc, "monitors", "R4_gate")
    assert chances_text(req, mon, 12) == ("88.6%@1%", "54.0%@5%")
    assert chances_text(req, mon, 11) == ("0.0%@1%", "0.0%@5%")


# --- the verdict is the monitor's answer, never a bound -----------------------------------------


GRID_THETA = [Fraction(1, 20), Fraction(1, 10), Fraction(1, 5)]
GRID_C = [Fraction(1, 50), Fraction(4, 5), Fraction(95, 100), Fraction(99, 100)]
GRID_ALPHA = [Fraction(1, 20), Fraction(1, 2)]
GRID_M = [1, 20]


@pytest.mark.parametrize("theta,c,alpha,m", list(itertools.product(GRID_THETA, GRID_C, GRID_ALPHA, GRID_M)))
def test_verdict_agrees_with_the_monitor_answer(theta, c, alpha, m):
    req, mon = rate(str(float(theta)), str(float(c)), str(float(alpha)), min_samples=m)
    minimum = _min(req, mon)
    for n in (0, 1, 2, 5, 14, 29, 40):
        for k in range(n + 1):
            answer = monitor_answer(req, mon, n, k)
            verdict = requirement_verdict(answer, n, minimum)
            if answer["verdict"] == "MET":
                assert verdict == "met"
            else:
                assert verdict != "met"
            if answer["verdict"] == "BREACHED":
                assert verdict == "not_met"
            else:
                assert verdict != "not_met"
            if verdict == "design_too_small":
                assert answer["verdict"] == "UNKNOWN" and (answer["reason"] == "insufficient" or n < minimum)
            if answer["verdict"] == "UNKNOWN" and answer["reason"] == "inconclusive" and n >= minimum:
                assert verdict == "not_shown"
        assert met_set(req, mon, n) == tuple(k for k in range(n + 1) if monitor_answer(req, mon, n, k)["verdict"] == "MET")


def test_a_design_too_small_row_can_never_be_met_at_that_size():
    for theta, c in itertools.product(GRID_THETA, GRID_C):
        req, mon = rate(str(float(theta)), str(float(c)))
        minimum = minimum_of(str(float(theta)), str(float(c)))
        for n in range(1, minimum):
            assert met_set(req, mon, n) == ()
        assert 0 in met_set(req, mon, minimum) or minimum == 1


# --- lint rows --------------------------------------------------------------------------------------


def lint_rows(doc) -> List[Dict[str, Any]]:
    return analyze_realizations(doc).rows


def test_lint_rows_for_a_ten_example_holdout():
    doc = safe_load(SHORT.read_text())
    pick(doc, "realizations", "R1_realization")["examples"]["holdout"] = 10
    row = next(r for r in lint_rows(doc) if r["requirement"] == "R1")
    assert (row["limit"], row["best_bound"], row["pass_good"], row["pass_limit"], row["verdict"]) == (
        "10.0%", "25.9%", "0.0%@5%", "0.0%@10%", "design_too_small")


def test_lint_rows_for_the_short_example():
    rows = {r["requirement"]: r for r in lint_rows(safe_load(SHORT.read_text()))}
    assert [rows["R1"][c] for c in ("limit", "best_bound", "pass_good", "pass_limit", "state", "verdict")] == [
        "10.0%", "19.3%", "0.0%@5%", "0.0%@10%", "too_few_examples", "design_too_small"]
    assert [rows["R4"][c] for c in ("limit", "best_bound", "pass_good", "pass_limit", "state", "verdict")] == [
        "0", "22.1%", "88.6%@1%", "54.0%@5%", "realized", "not_shown"]


def test_lint_row_of_a_metered_requirement_has_no_verdict():
    rows = {r["requirement"]: r for r in lint_rows(module())}
    assert [rows["R6"][c] for c in ("limit", "best_bound", "pass_good", "pass_limit", "verdict")] == ["-"] * 5


def test_lint_row_without_a_realization_has_no_verdict():
    doc = module()
    doc["realizations"] = [z for z in doc["realizations"] if z["requirement"] != "R4"]
    row = next(r for r in lint_rows(doc) if r["requirement"] == "R4")
    assert row["state"] == "not_realized" and row["verdict"] == "-"


def test_lint_has_a_star_row_for_two_monitors():
    doc = module()
    pick(doc, "realizations", "R1_realization")["examples"]["holdout"] = 29
    doc["monitors"].append({
        "name": "R1_gate_80", "requirement": "R1", "phase": "promotion", "evidence": {"source": "evaluation_set"},
        "decision": {"method": "clopper_pearson_rational_v2", "confidence": 0.80, "false_alarm_budget": 0.05},
    })
    rows = [r for r in lint_rows(doc) if r["requirement"] == "R1"]
    assert [r["monitor"] for r in rows] == ["R1_gate", "R1_gate_80", "*"]
    assert [r["verdict"] for r in rows] == ["not_shown", "not_shown", "not_shown"]
    assert (rows[2]["pass_good"], rows[2]["pass_limit"], rows[2]["best_bound"]) == ("22.6%@5%", "4.7%@10%", "-")
    assert [r["minimum"] for r in rows] == [29, 16, 29]


def test_the_old_support_note_is_gone():
    notes = analyze_realizations(safe_load(SHORT.read_text())).notes
    assert not any("clean holdout examples support" in n for n in notes)


# --- every accepted count prints a value; the limit is printed exactly -----------------------------------

import time

from tvl.requirement_verdict import chance_tenths, fmt_limit, met_max, planning_note


def zero_tolerance(min_samples: int = 1):
    return {"name": "Z", "kind": "zero_tolerance"}, {"name": "Z_gate", "requirement": "Z", "phase": "promotion", "decision": {"min_samples": min_samples}}


def lint_doc(req, mon, holdout: int):
    return {
        "tvl_version": "1.8",
        "tvl": {"module": "m"},
        "evaluation_set": {"dataset": "d", "version": 1, "examples": 10, "holdout": {"dataset": "h", "examples": holdout, "sealed": True}},
        "tvars": [{"name": "v", "type": "enum[str]", "domain": ["a"]}],
        "requirements": [{**req, "unit": "invocation", "violation": {"checker": "customer:M1", "label_in": ["failed"]}}],
        "monitors": [{**mon, "evidence": {"source": "evaluation_set"}}],
        "realizations": [{
            "name": "Z_realization", "requirement": req["name"], "status": "confirmed", "implementation": [{"variable": "v"}],
            "checker": "customer:M1", "examples": {"tuning": 1, "holdout": holdout},
        }],
    }


@pytest.mark.parametrize("n", [2001, 100_000])
def test_zero_tolerance_prints_values_at_large_counts(n):
    req, mon = zero_tolerance()
    started = time.perf_counter()
    row = next(r for r in analyze_realizations(lint_doc(req, mon, n)).rows if r["requirement"] == "Z")
    assert time.perf_counter() - started < 5
    assert row["best_bound"] == ("0.2%" if n == 2001 else "0.1%")
    assert (row["pass_good"], row["pass_limit"]) == ("0.0%@1%", "0.0%@5%")
    assert row["verdict"] == "not_shown" and row["limit"] == "0"


@pytest.mark.parametrize("n,bound", [(2001, "0.2%"), (100_000, "0.1%")])
def test_rate_bound_prints_values_at_large_counts(n, bound):
    req, mon = rate()
    mon = {**mon, "name": "Z_gate", "requirement": "Z"}
    req = {**req, "name": "Z"}
    started = time.perf_counter()
    row = next(r for r in analyze_realizations(lint_doc(req, mon, n)).rows if r["requirement"] == "Z")
    elapsed = time.perf_counter() - started
    assert elapsed < 5, elapsed
    assert row["best_bound"] == bound
    assert row["pass_good"] == "100.0%@5%"
    assert row["pass_limit"].endswith("@10%") and row["pass_limit"] != "-"
    assert "-" not in (row["limit"], row["best_bound"])


def test_large_counts_in_the_gate_report():
    req, mon = rate()
    result = {"verdict": "UNKNOWN", "reason": "inconclusive", "counts": {"n": 100_000, "k": 9_000, "u": 0, "pl": 0}}
    started = time.perf_counter()
    fields = monitor_report(req, mon, result)
    assert time.perf_counter() - started < 5
    assert "-" not in (fields["upper_bound"], fields["lower_bound"], fields["pass_good"], fields["pass_limit"])


def test_fast_met_boundary_agrees_with_asking_the_monitor_for_every_k():
    for theta, c, alpha, m in itertools.product(GRID_THETA, GRID_C, GRID_ALPHA, GRID_M):
        req, mon = rate(str(float(theta)), str(float(c)), str(float(alpha)), min_samples=m)
        for n in (0, 1, 2, 7, 29, 60):
            ks = met_set(req, mon, n)
            assert met_max(req, mon, n) == (ks[-1] if ks else -1)
            assert ks == tuple(range(len(ks)))  # always a prefix {0..K}


def test_rounded_chances_match_the_exact_sum():
    from tvl.requirement_verdict import _tenths, stated_rates

    for theta, c in itertools.product(GRID_THETA, GRID_C):
        req, mon = rate(str(float(theta)), str(float(c)))
        for n in (1, 5, 14, 29, 59, 120):
            for p in stated_rates(req):
                assert chance_tenths(req, [mon], n, p) == _tenths(pass_chance(req, mon, n, p))


def test_bounds_match_the_exact_search_for_many_counts():
    from tvl.requirement_verdict import _cdf

    for n, k in [(40, 3), (200, 20), (500, 0), (500, 7), (1000, 120)]:
        for conf in (Fraction(80, 100), Fraction(95, 100)):
            t = upper_bound_tenths(n, k, conf)
            assert _cdf(n, k, Fraction(t, 1000)) <= 1 - conf
            assert t == 0 or _cdf(n, k, Fraction(t - 1, 1000)) > 1 - conf


@pytest.mark.parametrize(
    "theta,limit,good,at_limit",
    [("0.1", "10.0%", "5", "10"), ("0.1004", "10.04%", "5.02", "10.04"), ("0.125", "12.5%", "6.25", "12.5"), ("0.05", "5.0%", "2.5", "5")],
)
def test_the_limit_and_the_stated_rates_are_printed_exactly(theta, limit, good, at_limit):
    req, mon = rate(theta)
    assert fmt_limit(req) == limit
    pass_good, pass_limit = chances_text(req, mon, 100)
    assert pass_good.endswith(f"@{good}%") and pass_limit.endswith(f"@{at_limit}%")


def test_zero_tolerance_best_bound_at_8_12_and_22_clean_examples():
    zero_tolerance(8)
    got = {n: fmt_tenths(upper_bound_tenths(n, 0, Fraction(95, 100))) for n in (8, 12, 22)}
    assert got == {8: "31.3%", 12: "22.1%", 22: "12.8%"}


def test_the_note_says_when_its_search_stops():
    req, mon = zero_tolerance()
    note = planning_note("Z", req, [(mon, 1)], 2001)
    assert note is not None and "no larger count reaches 80 %" in note and "0.0 % of the time at 2001" in note
