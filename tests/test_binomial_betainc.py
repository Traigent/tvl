"""binomial_tails: agreement with the exact sums, constant-time behaviour, unchanged verdicts."""
import time
from fractions import Fraction
from functools import cache
from math import comb

import pytest

from tvl import binomial, promotion_monitor
from tvl.binomial import binomial_lower_exact, binomial_tails, binomial_tails_exact
from tvl.promotion_monitor import evaluate_promotion_monitor

PS = [Fraction(1, 1000), Fraction(1, 100), Fraction(1, 10), Fraction(1, 3), Fraction(1, 2), Fraction(9, 10)]
NS = [1, 2, 5, 50, 500, 2000]
SMALLEST_NORMAL = Fraction(2.2250738585072014e-308)
RELATIVE = Fraction(1, 10**12)


@cache
def _exact_cdf(n, p):
    a, b = p.numerator, p.denominator
    total, out = 0, []
    for i in range(n + 1):
        total += comb(n, i) * a**i * (b - a) ** (n - i)
        out.append(Fraction(total, b**n))
    return out


def _exact(n, p, k):
    cdf = _exact_cdf(n, p)
    return (Fraction(1) - cdf[k - 1] if k > 0 else Fraction(1)), cdf[k]


def _close(value, exact):
    if exact < SMALLEST_NORMAL:
        return 0 <= value <= 1e-300
    return abs(Fraction(value) - exact) <= RELATIVE * exact


@pytest.mark.parametrize("n", NS)
def test_tails_agree_with_exact_sums_for_every_k(n):
    for p in PS:
        for k in range(n + 1):
            exact_upper, exact_lower = _exact(n, p, k)
            upper, lower = binomial_tails(n, p, k)
            assert _close(upper, exact_upper), (n, p, k, upper, float(exact_upper))
            assert _close(lower, exact_lower), (n, p, k, lower, float(exact_lower))


def test_edges_exact_and_index_semantics():
    p = Fraction(1, 3)
    for n in range(0, 12):
        for k in range(-(n + 2), n + 3):
            try:
                expected = binomial_tails_exact(n, p, k)
            except IndexError:
                with pytest.raises(IndexError):
                    binomial_tails(n, p, k)
                continue
            got = binomial_tails(n, p, k)
            for g, e in zip(got, expected):
                assert e in (0, 1) and g == e or _close(g, e), (n, k, got, expected)
    with pytest.raises(ValueError):
        binomial_tails(-1, p, 0)


@pytest.mark.parametrize("n,k", [(1_000_000_000, 0), (1_000_000_000, 50_000_000), (100_000, 5_000)])
def test_large_n_is_constant_time(n, k):
    start = time.perf_counter()
    upper, lower = binomial_tails(n, Fraction(1, 10), k)
    assert time.perf_counter() - start < 1
    assert 0 <= upper <= 1 and 0 <= lower <= 1


def test_promotion_monitor_large_case_finishes():
    start = time.perf_counter()
    result = evaluate_promotion_monitor(
        {"kind": "rate_bound", "max_rate": 0.1},
        {"decision": {"min_samples": 5, "false_alarm_budget": 0.05, "confidence": 0.8}},
        {"n": 1_000_000_000, "k": 0, "u": 0, "pl": 0},
    )
    assert time.perf_counter() - start < 1
    assert result["verdict"] == "MET"


def _reference_verdict(theta, budget, confidence, n, k, minimum=1):
    """Rate-bound verdict from the exact rational tails alone (the definition)."""
    if n < minimum:
        return "UNKNOWN"
    upper, lower = _exact(n, theta, k)
    if k >= 1 and upper < budget:
        return "BREACHED"
    if k < n and lower <= 1 - confidence:
        return "MET"
    return "UNKNOWN"


def _monitor_verdict(theta, budget, confidence, n, k, minimum=1):
    mon = {"decision": {"min_samples": minimum, "false_alarm_budget": budget, "confidence": confidence}}
    return evaluate_promotion_monitor(
        {"kind": "rate_bound", "max_rate": theta}, mon, {"n": n, "k": k, "u": 0, "pl": 0})["verdict"]


SCAN_THETAS = [Fraction(1, 2), Fraction(1, 3), Fraction(1, 10), Fraction(1, 100),
               Fraction(3, 10), Fraction(1, 4), Fraction(2, 3), Fraction(9, 10)]
SCAN_PAIRS = [(Fraction(1, 20), Fraction(4, 5)), (Fraction(1, 2), Fraction(1, 2)),
              (Fraction(1, 4), Fraction(3, 4)), (Fraction(1, 8), Fraction(7, 8)),
              (Fraction(1, 2400), Fraction(9, 10)), (Fraction(1, 20), Fraction(1, 2))]


def _scan(thetas, pairs, ns):
    mismatches = []
    for theta in thetas:
        for budget, confidence in pairs:
            for n in ns:
                for k in range(n + 1):
                    if _monitor_verdict(theta, budget, confidence, n, k) != _reference_verdict(
                            theta, budget, confidence, n, k):
                        mismatches.append((theta, budget, confidence, n, k))
    return mismatches


@pytest.mark.parametrize("n,k", [(15, 8), (47, 24), (53, 27), (15, 7)])
def test_exact_ties_decided_exactly(n, k):
    half = Fraction(1, 2)
    assert _monitor_verdict(half, half, half, n, k) == _reference_verdict(half, half, half, n, k)


def test_verdicts_match_exact_definition_small_grid():
    ns = list(range(1, 61)) + [100, 101, 200]
    assert _scan(SCAN_THETAS, SCAN_PAIRS, ns) == []


def test_verdicts_match_exact_definition_full_scan():
    assert _scan(SCAN_THETAS, SCAN_PAIRS, range(1, 251)) == []


@pytest.mark.parametrize("k", [0, 50_000_000])
def test_monitor_large_n_away_from_a_tie_is_fast(k):
    start = time.perf_counter()
    verdict = _monitor_verdict(Fraction(1, 10), Fraction(1, 20), Fraction(4, 5), 1_000_000_000, k)
    assert time.perf_counter() - start < 1
    assert verdict in ("MET", "BREACHED", "UNKNOWN")


def test_tie_path_at_n_100000_uses_exact_and_finishes():
    n, k, theta = 100_000, 49_900, Fraction(1, 2)
    threshold = binomial_lower_exact(n, theta, k)
    start = time.perf_counter()
    verdict = _monitor_verdict(theta, Fraction(1, 2), 1 - threshold, n, k)
    elapsed = time.perf_counter() - start
    print(f"tie path n={n}: {elapsed:.3f}s")
    assert verdict == "MET"  # lower == 1 - confidence exactly, and the test is "<="
    assert elapsed < 60
