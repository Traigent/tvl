"""Generic binomial tails, without a runtime verdict procedure.

``binomial_tails`` evaluates in double precision through the regularized incomplete beta
function (constant time in n). ``binomial_cdf_exact`` and ``binomial_tails_exact`` are the
exact rational reference sums: cost grows with n, so use them only for small n or as an oracle.
"""
from fractions import Fraction
from functools import lru_cache
from math import comb
from typing import List, Tuple

from scipy.special import betainc, betaincc

# Bounded: the table is O(n^2) bits per (n, p), so only a few recent ones are kept.
CDF_CACHE_SIZE = 4


@lru_cache(maxsize=CDF_CACHE_SIZE)
def binomial_cdf_exact(n: int, p: Fraction) -> Tuple[Fraction, ...]:
    """Exact common-denominator binomial cumulative sums T^-(n, p, j) for j = 0..n."""
    if n < 0:
        raise ValueError("n must be >= 0")
    a, b = p.numerator, p.denominator
    denominator = b**n
    cumulative = 0
    values: List[Fraction] = []
    for i in range(n + 1):
        cumulative += comb(n, i) * (a**i) * ((b - a) ** (n - i))
        values.append(Fraction(cumulative, denominator))
    return tuple(values)


def _term(n: int, a: int, b: int, i: int) -> int:
    return comb(n, i) * (a**i) * ((b - a) ** (n - i))


def _cdf_at(n: int, p: Fraction, j: int) -> Fraction:
    """T^-(n, p, j) for 0 <= j <= n, summing only the cheaper side exactly."""
    a, b = p.numerator, p.denominator
    denominator = b**n
    if j <= n - j:
        return Fraction(sum(_term(n, a, b, i) for i in range(j + 1)), denominator)
    rest = sum(_term(n, a, b, i) for i in range(j + 1, n + 1))
    return Fraction(denominator - rest, denominator)


def binomial_tails_exact(n: int, p: Fraction, k: int) -> Tuple[Fraction, Fraction]:
    """Return (T^+(n, p, k), T^-(n, p, k)) in exact rational arithmetic (reference; slow for large n).

    Computes only the two cumulative sums needed, never the full table.
    Index semantics match the table: negative k indexes from the end,
    and k - 1 > n raises IndexError.
    """
    if n < 0:
        raise ValueError("n must be >= 0")

    def at(j: int) -> Fraction:
        if not -(n + 1) <= j <= n:
            raise IndexError("tuple index out of range")
        return _cdf_at(n, p, j % (n + 1))

    upper = Fraction(1) - at(k - 1) if k > 0 else Fraction(1)
    lower = at(k) if k <= n else Fraction(1)
    return upper, lower


def binomial_tails(n: int, p: Fraction, k: int) -> Tuple[float, float]:
    """Return (T^+(n, p, k), T^-(n, p, k)) = (P[X >= k], P[X <= k]) for X ~ Binomial(n, p).

    Double-precision values (not exact rationals) from the regularized incomplete beta function,
    constant time in n: P[X >= k] = I_p(k, n-k+1) and P[X <= k] = 1 - I_p(k+1, n-k), the latter
    through the complementary ``betaincc``, never a subtraction from 1, so small tails keep
    relative accuracy. Values that are exactly 0 or 1 mathematically (k <= 0, k >= n for the
    lower tail, k > n for the upper tail) are returned exactly. Index semantics match
    ``binomial_tails_exact``: negative k indexes from the end and k - 1 > n raises IndexError.
    The exact sums remain available as ``binomial_tails_exact`` for small n.
    """
    if n < 0:
        raise ValueError("n must be >= 0")
    if k - 1 > n or (k < 0 and k < -(n + 1)):
        raise IndexError("tuple index out of range")
    prob = float(p)
    upper = 1.0
    if k > 0:
        upper = 0.0 if k > n else float(betainc(k, n - k + 1, prob))
    j = k % (n + 1) if k < 0 else k
    lower = 1.0 if j >= n else float(betaincc(j + 1, n - j, prob))
    return upper, lower
