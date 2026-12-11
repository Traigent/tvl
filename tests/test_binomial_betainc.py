"""binomial_tails: agreement with the exact sums, constant-time behaviour, unchanged verdicts."""
import time
from fractions import Fraction
from functools import cache
from math import comb

import pytest

from tvl import binomial, promotion_monitor
from tvl.binomial import binomial_tails, binomial_tails_exact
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


def test_verdicts_identical_to_exact_tails(monkeypatch):
    def verdicts():
        out = {}
        for theta in (0.1, 0.01, 0.5, 0.05, 0.3):
            for budget, confidence in ((0.05, 0.8), (0.05 / 120, 0.95), (1 / 2400, 0.9), (0.2, 0.5)):
                mon = {"decision": {"min_samples": 5, "false_alarm_budget": budget, "confidence": confidence}}
                for n in range(0, 201):
                    for k in range(n + 1):
                        res = evaluate_promotion_monitor(
                            {"kind": "rate_bound", "max_rate": theta}, mon, {"n": n, "k": k, "u": 0, "pl": 0})
                        out[(theta, budget, confidence, n, k)] = (res["verdict"], res["reason"])
        return out

    new = verdicts()
    monkeypatch.setattr(promotion_monitor, "binomial_tails", binomial_tails_exact)
    old = verdicts()
    assert [key for key in old if old[key] != new[key]] == []
