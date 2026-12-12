"""Generic binomial tails, without a runtime verdict procedure.

``binomial_tails`` evaluates in double precision through the regularized incomplete beta
function (constant time in n). ``binomial_cdf_exact`` and ``binomial_tails_exact`` are the
exact rational reference sums: cost grows with n, so use them only for small n or as an oracle.
"""
from fractions import Fraction
from functools import lru_cache
from math import comb, nextafter, inf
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


def _sum_terms(n: int, a: int, b: int, lo: int, hi: int) -> int:
    """Sum of _term(n, a, b, i) for lo <= i <= hi (hi may be below lo, giving 0).

    Each term follows from the previous by an exact integer ratio, so the cost is linear in
    the number of terms instead of recomputing a binomial coefficient and two powers per term.
    """
    if hi < lo:
        return 0
    if a == 0 or a == b:  # degenerate p: no usable ratio, sum term by term
        return sum(_term(n, a, b, i) for i in range(lo, hi + 1))
    term = _term(n, a, b, lo)
    total = term
    for i in range(lo, hi):
        term = term * (n - i) * a // ((i + 1) * (b - a))
        total += term
    return total


def _cdf_at(n: int, p: Fraction, j: int) -> Fraction:
    """T^-(n, p, j) for 0 <= j <= n, summing only the cheaper side exactly."""
    a, b = p.numerator, p.denominator
    denominator = b**n
    if j <= n - j:
        return Fraction(_sum_terms(n, a, b, 0, j), denominator)
    rest = _sum_terms(n, a, b, j + 1, n)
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


def binomial_tails(n: int, p: "Fraction | float", k: int) -> Tuple[float, float]:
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


def binomial_tails_bracketed(n: int, p: Fraction, k: int) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """Return ((upper_lo, upper_hi), (lower_lo, lower_hi)) enclosing the exact tails of the rational p.

    float(p) differs from p by at most half a unit in the last place, so the neighbouring
    doubles p_lo < p <= p_hi (or p_lo <= p < p_hi) bracket p. T^+ is nondecreasing and T^-
    nonincreasing in p, hence evaluating at p_lo and p_hi brackets the exact tails up to the
    evaluation error of the incomplete beta function alone. The rounding of p itself, which
    dominates when p or 1 - p is tiny or n is large, is therefore inside the interval, not
    ignored. Callers add their own relative allowance for the evaluation error.
    """
    centre = float(p)
    low = binomial_tails(n, max(0.0, nextafter(centre, -inf)), k)
    high = binomial_tails(n, min(1.0, nextafter(centre, inf)), k)
    return (low[0], high[0]), (high[1], low[1])


def binomial_upper_exact(n: int, p: Fraction, k: int) -> Fraction:
    """Exact T^+(n, p, k) = P[X >= k] for 1 <= k <= n, from the single cheaper cumulative sum."""
    return Fraction(1) - _cdf_at(n, p, k - 1)


def binomial_lower_exact(n: int, p: Fraction, k: int) -> Fraction:
    """Exact T^-(n, p, k) = P[X <= k] for 0 <= k <= n, from the single cheaper cumulative sum."""
    return _cdf_at(n, p, k)
