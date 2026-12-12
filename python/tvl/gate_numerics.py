"""Exact arithmetic for the statistical decisions of the promotion gate and the measurement checks.

A decision (a margin crossed, a band edge crossed, a variance that is zero) never rests on a
float subtraction or on a squared float. Numbers are read as the decimals they are written as
(``0.1`` is 1/10), every numerator, residual and variance is formed exactly, and only the final
statistic is converted to a float, with a scale that cannot underflow or overflow: a value
beyond the float range saturates to infinity, a value below it becomes 0.0, never an exception.
The gate (Welch, paired, TOST), the objective validator and the band checks all use this module.
"""
from __future__ import annotations

import math
import numbers
from decimal import Decimal
from fractions import Fraction
from math import isqrt
from typing import Any, List, Optional, Sequence, Tuple


def exact(x: Any) -> Fraction:
    """The decimal number ``x`` is written as: ``0.1`` is 1/10, not the nearest binary float.

    Raises ``ValueError`` for a value that is not a finite real number."""
    if isinstance(x, Fraction):
        return x
    if isinstance(x, numbers.Integral) and not isinstance(x, bool):
        return Fraction(int(x))
    m, e = _decimal_parts(x)
    return Fraction(m) * _pow10(e)


def _pow10(e: int) -> Fraction:
    return Fraction(10 ** e) if e >= 0 else Fraction(1, 10 ** -e)


def _decimal_parts(x: Any) -> Tuple[int, int]:
    """``(m, e)`` with ``x = m * 10**e`` exactly, for a finite real or an integer."""
    if isinstance(x, bool):
        raise ValueError("not a number")
    if isinstance(x, numbers.Integral):
        return int(x), 0
    value = float(x)
    if not math.isfinite(value):
        raise ValueError("not a finite number")
    sign, digits, exponent = Decimal(repr(value)).as_tuple()
    m = int("".join(map(str, digits)) or "0")
    return (-m if sign else m), int(exponent)


def to_float(q: Fraction) -> float:
    """``q`` as a float, correctly rounded; beyond the float range it saturates to ±infinity."""
    try:
        return float(q)
    except OverflowError:
        return math.inf if q > 0 else -math.inf


def sqrt_float(q: Fraction) -> float:
    """The square root of a non-negative exact number as a float, with no intermediate overflow or underflow."""
    if q < 0:
        raise ValueError("square root of a negative number")
    if q == 0:
        return 0.0
    p, d = q.numerator, q.denominator
    # Scale by an even power of two so the integer root keeps more than 60 significant bits.
    shift = max(0, 2 * ((140 - (p.bit_length() - d.bit_length())) // 2))
    root = isqrt((p << shift) // d)
    try:
        return math.ldexp(root, -(shift // 2))
    except OverflowError:
        return math.inf


def ratio_over_sqrt(numerator: Fraction, variance: Fraction) -> float:
    """``numerator / sqrt(variance)`` for a positive exact ``variance``: the t statistic of an exact numerator.

    Saturates to ±infinity and underflows to 0.0; a zero numerator is exactly 0.0."""
    if variance <= 0:
        raise ValueError("variance must be positive")
    if numerator == 0:
        return 0.0
    magnitude = sqrt_float(numerator * numerator / variance)
    return magnitude if numerator > 0 else -magnitude


def t_statistic(numerator: Fraction, variance: Fraction) -> float:
    """``numerator / sqrt(variance)``, taking its limit ±infinity (0.0 for a zero numerator) when ``variance`` is 0."""
    if variance > 0:
        return ratio_over_sqrt(numerator, variance)
    if variance != 0:
        raise ValueError("variance must be a non-negative number")
    if numerator == 0:
        return 0.0
    return math.copysign(math.inf, numerator)


def _scaled(values: Sequence[Any]) -> Tuple[List[int], int]:
    """``values`` as integers over one power of ten: ``value = ints[i] * 10**e``."""
    parts = [_decimal_parts(v) for v in values]
    e = min((p[1] for p in parts), default=0)
    return [m * 10 ** (exp - e) for m, exp in parts], e


def _moments(ints: List[int], e: int) -> Tuple[Fraction, Fraction]:
    n = len(ints)
    total = sum(ints)
    mean = Fraction(total, n) * _pow10(e)
    if n < 2:
        return mean, Fraction(0)
    squares = sum((n * x - total) ** 2 for x in ints)
    return mean, Fraction(squares, n * n * (n - 1)) * _pow10(2 * e)


def sample_moments(samples: Sequence[Any]) -> Tuple[Fraction, Fraction]:
    """``(mean, variance with ddof=1)`` of the decimals ``samples`` are written as, exactly (variance 0 for one)."""
    ints, e = _scaled(samples)
    return _moments(ints, e)


def paired_moments(candidate: Sequence[Any], incumbent: Sequence[Any]) -> Tuple[Fraction, Fraction]:
    """``(mean, variance with ddof=1)`` of the pairwise differences ``candidate - incumbent``, formed exactly."""
    ints, e = _scaled([*candidate, *incumbent])
    n = len(candidate)
    return _moments([ints[i] - ints[n + i] for i in range(n)], e)


def band_edges(target: Any) -> Optional[Tuple[Fraction, Fraction]]:
    """The exact edges of a band target, ``[low, high]`` or ``{center, tol}``; None when it is neither."""
    if isinstance(target, list) and len(target) == 2:
        return exact(target[0]), exact(target[1])
    if isinstance(target, dict):
        center = exact(target.get("center", 0))
        tol = exact(target.get("tol", 0))
        return center - tol, center + tol
    return None


def variance_is_degenerate(variance: Fraction, input_scale: float, ulps: int = 32) -> bool:
    """True when an exact variance is effectively zero: at most the square of ``ulps`` units in the last place of
    the input scale. The test is exact; nothing is squared in floating point."""
    if variance <= 0:
        return True
    bound = Fraction(ulps * math.ulp(abs(input_scale)))
    return variance <= bound * bound
