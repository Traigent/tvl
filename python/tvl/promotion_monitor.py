"""Promotion evaluation for fully resolved evidence using standard binomial tests (tails in double precision).

Evidence needing partial-observation interpretation is refused with a closed reason.
This module contains no runtime window or unresolved-count decision procedure.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Any, Callable, Dict, Mapping, Tuple

from .binomial import binomial_lower_exact, binomial_tails_bracketed, binomial_upper_exact
from .canonical import RuntimeClosedError, to_fraction

# Relative allowance for the evaluation error of the incomplete beta function in double precision.
# Measured agreement with the exact sums is below 1e-12 relative (tests/test_binomial_betainc.py);
# 1e-9 leaves three orders of magnitude of margin. It is an assumption about the library, not a proof.
EVAL_ALLOWANCE = Fraction(1, 10**9)
# The relative accuracy of the double-precision tail degrades once intermediate terms approach the
# underflow range (measured: about 1e-12 down to tails of 1e-260, 6e-6 near 1e-270, total loss
# beyond 1e-280). A threshold below 1e-200 therefore never lets the float decide: the exact
# rational tail does, which stays cheap because such thresholds need a tail this small.
TINY_THRESHOLD = Fraction(1, 10**200)


def _below(bracket: Tuple[float, float], threshold: Fraction, exact_tail: Callable[[], Fraction], strict: bool) -> bool:
    """Return tail < threshold (strict) or tail <= threshold, as the exact rational comparison would.

    ``bracket`` = (lo, hi) encloses the exact tail up to EVAL_ALLOWANCE relative error; the
    enclosure already contains the rounding of the rate (see binomial_tails_bracketed). All
    comparisons are between exact values of doubles and the exact rational threshold. The float
    decides only when the whole enclosure lies strictly on one side of the threshold; otherwise
    (including every tie) the exact rational tail from the rational rate decides.

        hi * (1 + A) < threshold  =>  tail < threshold  (so also tail <= threshold)
        lo * (1 - A) > threshold  =>  tail > threshold  (so neither holds)
    """
    lo, hi = Fraction(bracket[0]), Fraction(bracket[1])
    if threshold >= TINY_THRESHOLD:
        if hi * (1 + EVAL_ALLOWANCE) < threshold:
            return True
        if lo * (1 - EVAL_ALLOWANCE) > threshold:
            return False
    tail = exact_tail()
    return tail < threshold if strict else tail <= threshold


def evaluate_promotion_monitor(
    req: Mapping[str, Any], mon: Mapping[str, Any], outcome: Mapping[str, Any],
) -> Dict[str, Any]:
    """Evaluate complete promotion counts; unresolved evidence requires an external engine.

    An ``aggregate_bound`` requirement (RFC 0013 2.2(2)) is judged on its ``{n, sum, complete}`` outcome instead.
    """
    if req.get("kind") == "aggregate_bound":
        from .runtime_aggregate import promotion_aggregate_verdict

        return promotion_aggregate_verdict(req, outcome)
    if not {"n", "k"} <= outcome.keys():
        raise RuntimeClosedError("runtime_report_conservation")
    counts = {key: outcome.get(key, 0) for key in ("n", "k", "u", "pl")}
    verdict, reason = "UNKNOWN", "insufficient"
    if any(type(value) is not int or value < 0 for value in counts.values()) or counts["k"] > counts["n"]:
        raise RuntimeClosedError("runtime_report_conservation")
    n, k = counts["n"], counts["k"]
    decision = mon.get("decision") or {}
    minimum = decision.get("min_samples", 1)
    if type(minimum) is not int or minimum < 1:
        raise RuntimeClosedError("runtime_invalid_profile")
    if counts["u"] or counts["pl"]:
        reason = "engine_required"
    elif req.get("kind") == "zero_tolerance":
        if outcome.get("complete") is not True:
            reason = "incomplete"
        elif k:
            verdict, reason = "BREACHED", None
        elif n < minimum:
            reason = "insufficient"
        else:
            verdict, reason = "MET", None
    elif req.get("kind") == "rate_bound":
        theta = to_fraction(req.get("max_rate"))
        budget = to_fraction(decision.get("false_alarm_budget"))
        confidence = to_fraction(decision.get("confidence"))
        if not (0 < theta < 1 and 0 < budget < 1 and 0 < confidence < 1):
            raise RuntimeClosedError("runtime_invalid_profile")
        if n >= minimum:
            upper, lower = binomial_tails_bracketed(n, theta, k)
            if k >= 1 and _below(upper, budget, lambda: binomial_upper_exact(n, theta, k), True):
                verdict, reason = "BREACHED", None
            elif k < n and _below(lower, 1 - confidence, lambda: binomial_lower_exact(n, theta, k), False):
                verdict, reason = "MET", None
            else:
                reason = "inconclusive"
    else:
        raise RuntimeClosedError("runtime_unknown_kind")
    return {
        "verdict": verdict,
        "reason": reason,
        "mapped_decision": "Reject" if verdict == "BREACHED" else "pass" if verdict == "MET" else "NoDecision",
        "counts": counts,
    }
