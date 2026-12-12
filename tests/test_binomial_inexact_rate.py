"""Verdicts for rates that are not representable in binary64 match the exact rational definition.

The oracle uses only fractions.Fraction built from the decimal text of the inputs.
"""
import random
from fractions import Fraction
from math import comb

import pytest

from tvl.promotion_monitor import evaluate_promotion_monitor

TINY = Fraction(1, 10**40)


def _tails(n, p, k):
    a, b = p.numerator, p.denominator
    cdf = lambda j: Fraction(sum(comb(n, i) * a**i * (b - a) ** (n - i) for i in range(j + 1)), b**n)
    return (1 - cdf(k - 1) if k > 0 else Fraction(1)), cdf(k)


def _reference(theta, budget, confidence, n, k, minimum=1):
    if n < minimum:
        return "UNKNOWN"
    upper, lower = _tails(n, theta, k)
    if k >= 1 and upper < budget:
        return "BREACHED"
    if k < n and lower <= 1 - confidence:
        return "MET"
    return "UNKNOWN"


def _monitor(theta, budget, confidence, n, k, minimum=1):
    mon = {"decision": {"min_samples": minimum, "false_alarm_budget": budget, "confidence": confidence}}
    return evaluate_promotion_monitor(
        {"kind": "rate_bound", "max_rate": theta}, mon, {"n": n, "k": k, "u": 0, "pl": 0})["verdict"]


def _check(rate_text, n, k):
    """Thresholds equal to the exact tails, and one unit above and below them."""
    theta = Fraction(rate_text)
    upper, lower = _tails(n, theta, k)
    bad = []
    for delta in (0, TINY, -TINY):
        for budget, conf in ((upper + delta, "0.5"), (Fraction(1, 2), 1 - (lower + delta))):
            if not (0 < budget < 1 and 0 < Fraction(conf) < 1):
                continue
            want = _reference(theta, budget, Fraction(conf), n, k)
            got = _monitor(rate_text, budget, Fraction(conf), n, k)
            if got != want:
                bad.append((rate_text, n, k, float(delta), got, want))
    return bad


def test_reported_example_exact_tie_is_met():
    rate = "0.9999999999999998"
    got = _monitor(rate, "0.05", rate, 1, 0)
    assert got == _reference(Fraction(rate), Fraction("0.05"), Fraction(rate), 1, 0) == "MET"


@pytest.mark.parametrize("rate", ["0.1", "0.3", "0.7", "0.9", "0.123456789", "0.9999999999999998",
                                  "0.9999999999999999", "0.0000000000000002", "0.000000000000001",
                                  "0.999999999999", "0.000000000001"])
def test_thresholds_at_and_next_to_the_exact_tail(rate):
    bad = []
    for n in range(1, 13):
        for k in range(n + 1):
            bad += _check(rate, n, k)
    assert bad == []


def test_ratio_rate_one_third():
    bad = []
    third = Fraction(1, 3)
    for n in range(1, 13):
        for k in range(n + 1):
            upper, lower = _tails(n, third, k)
            for delta in (0, TINY, -TINY):
                for budget, conf in ((upper + delta, Fraction(1, 2)), (Fraction(1, 2), 1 - (lower + delta))):
                    if 0 < budget < 1 and 0 < conf < 1:
                        want = _reference(third, budget, conf, n, k)
                        if _monitor(third, budget, conf, n, k) != want:
                            bad.append((n, k, float(delta)))
    assert bad == []


def _random_rate(rng):
    digits = rng.randint(1, 17)
    mantissa = rng.randint(1, 10**digits - 1)
    kind = rng.random()
    if kind < 0.3:
        return f"0.{'0' * rng.randint(0, 14)}{mantissa}"[:19]  # near 0
    if kind < 0.6:
        return "0." + "9" * rng.randint(1, 15) + str(rng.randint(0, 9))  # near 1
    return f"0.{mantissa:0{digits}d}"


def test_randomized_search_decimal_rates():
    rng = random.Random(20240601)
    bad = []
    for _ in range(3000):
        rate = _random_rate(rng)
        if not 0 < Fraction(rate) < 1:
            continue
        n = rng.randint(1, 60)
        for k in sorted({0, 1, n - 1, n, rng.randint(0, n), rng.randint(0, n)}):
            bad += _check(rate, n, k)
    assert bad == []


def test_large_n_with_inexact_rate_is_fast_away_from_a_tie():
    import time
    start = time.perf_counter()
    got = _monitor("0.1", "0.05", "0.8", 1_000_000_000, 0)
    assert time.perf_counter() - start < 1
    assert got == "MET"
