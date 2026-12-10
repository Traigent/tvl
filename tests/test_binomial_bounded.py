"""binomial.py: exact equality with the frozen old implementation, and bounded cost."""
import time
from fractions import Fraction
from functools import cache
from math import comb

import pytest

from tvl import binomial
from tvl.binomial import binomial_cdf_exact, binomial_tails_exact


@cache
def _old_cdf(n, p):
    if n < 0:
        raise ValueError("n must be >= 0")
    a, b = p.numerator, p.denominator
    denominator = b**n
    cumulative = 0
    values = []
    for i in range(n + 1):
        cumulative += comb(n, i) * (a**i) * ((b - a) ** (n - i))
        values.append(Fraction(cumulative, denominator))
    return tuple(values)


def _old_tails(n, p, k):
    values = _old_cdf(n, p)
    upper = Fraction(1) - values[k - 1] if k > 0 else Fraction(1)
    lower = values[k] if k <= n else Fraction(1)
    return upper, lower


PS = [Fraction(0), Fraction(1), Fraction(1, 2), Fraction(1, 3), Fraction(7, 10), Fraction(99, 100)]


def test_cdf_matches_old():
    for n in range(0, 61):
        for p in PS:
            assert binomial_cdf_exact(n, p) == _old_cdf(n, p)


def test_tails_match_old_over_grid():
    for n in range(0, 61):
        for p in PS:
            for k in range(-1, n + 2):
                assert binomial_tails_exact(n, p, k) == _old_tails(n, p, k), (n, p, k)


def test_tails_negative_k_match_old_including_exceptions():
    for n in range(0, 61):
        for p in PS:
            for k in (-2, -(n + 1), -(n + 2)):
                try:
                    expected = _old_tails(n, p, k)
                except Exception as exc:  # oracle may raise
                    with pytest.raises(type(exc)):
                        binomial_tails_exact(n, p, k)
                else:
                    assert binomial_tails_exact(n, p, k) == expected, (n, p, k)


def test_tails_edge_k_and_errors():
    p = Fraction(1, 3)
    assert binomial_tails_exact(5, p, 0) == _old_tails(5, p, 0)
    with pytest.raises(ValueError):
        binomial_tails_exact(-1, p, 0)
    with pytest.raises(ValueError):
        binomial_cdf_exact(-1, p)
    with pytest.raises(IndexError):
        _old_tails(5, p, 9)
    with pytest.raises(IndexError):
        binomial_tails_exact(5, p, 9)


def test_cache_is_bounded():
    assert binomial_cdf_exact.cache_info().maxsize is not None
    binomial_cdf_exact.cache_clear()
    for n in range(20):
        binomial_cdf_exact(n, Fraction(1, 2))
    assert binomial_cdf_exact.cache_info().currsize <= binomial_cdf_exact.cache_info().maxsize


def test_tails_large_n_is_fast_and_builds_no_table():
    binomial_cdf_exact.cache_clear()
    start = time.monotonic()
    upper, lower = binomial_tails_exact(200000, Fraction(1, 2), 5)
    assert time.monotonic() - start < 5
    assert binomial_cdf_exact.cache_info().currsize == 0
    n = 200000
    assert lower == Fraction(sum(comb(n, i) for i in range(6)), 2**n)
    assert upper == 1 - Fraction(sum(comb(n, i) for i in range(5)), 2**n)
