"""The Requirement verdict (RFC 0014): one value per promotion monitor, beside exact bounds and pass chances.

Everything here is a pure function in exact rational arithmetic. The verdict is a function of the
answer the promotion monitor itself returns (``evaluate_promotion_monitor``, the code path the gate
uses); it is never re-derived from a printed bound. ``n`` and the minimum only split the monitor's
``UNKNOWN(inconclusive)`` answer into ``design_too_small`` and ``not_shown``.

Printed bounds are rounded outward (upper up, lower down) to 0.1 percentage point. The rounding is
decided exactly: the smallest multiple of 0.1 pp that is at or above the upper bound is found by
testing the binomial tail at each candidate, so no floating point is involved.
"""

from __future__ import annotations

from decimal import MAX_EMAX, MIN_EMIN, ROUND_CEILING, ROUND_FLOOR, Context, Decimal, localcontext
from fractions import Fraction
from functools import lru_cache
from math import comb
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .canonical import RuntimeClosedError, to_fraction
from .promotion_monitor import evaluate_promotion_monitor

VERDICTS = ("met", "not_met", "design_too_small", "not_shown")
_CTX = Context(prec=100, Emax=MAX_EMAX, Emin=MIN_EMIN)
_GUARD = Decimal(10) ** -30
# The approximations carry 100 digits, so an absolute error of about 1e-95 whatever the threshold: a threshold within 1e-60
# of 0 or 1 is never decided on the approximation, which would round it onto the edge and lose the sign of the difference.
_ABSOLUTE_GUARD = Decimal(10) ** -60
# The search for the smallest n that reaches the planning target stops here.
PLANNING_N_LIMIT = 700
PLANNING_TARGET = Fraction(8, 10)
_ZERO_TOLERANCE_CONFIDENCE = Fraction(95, 100)
_ZERO_TOLERANCE_BUDGET = Fraction(5, 100)
_ROW_ORDER = ("NoDecision", "design_too_small", "not_shown")

Mapping_ = Mapping[str, Any]


# ---------------------------------------------------------------- the verdict


def requirement_verdict(answer: Mapping_, n: Optional[int], minimum: Optional[int]) -> str:
    """Requirement verdict of one monitor from the monitor's own answer (RFC 0014 2).

    ``answer`` is the dict ``evaluate_promotion_monitor`` returns (``verdict``, ``reason``).
    """
    verdict, reason = answer.get("verdict"), answer.get("reason")
    if verdict == "MET":
        return "met"
    if verdict == "BREACHED":
        return "not_met"
    if reason == "insufficient":
        return "design_too_small"
    if reason == "inconclusive":
        return "design_too_small" if n is not None and minimum is not None and n < minimum else "not_shown"
    return f"NoDecision({reason})"


def lint_verdict(n: int, minimum: Optional[int]) -> str:
    """Verdict a file alone can give: no observations exist, so it is only a size question."""
    return "design_too_small" if minimum is not None and n < minimum else "not_shown"


def join_requirement_verdicts(verdicts: Sequence[str]) -> str:
    """Report-only verdict of a Requirement with several monitors.

    Any ``not_met`` gives ``not_met``; all ``met`` gives ``met``; otherwise the kind a single
    monitor's own row order lists first: ``NoDecision(reason)`` (first declared monitor), then
    ``design_too_small``, then ``not_shown``. The gate ranks no UNKNOWN reason; this changes no gate outcome.
    """
    if "not_met" in verdicts:
        return "not_met"
    if verdicts and all(v == "met" for v in verdicts):
        return "met"
    for kind in _ROW_ORDER:
        for v in verdicts:
            if v.startswith(kind):
                return v
    return "not_shown"


# ---------------------------------------------------------------- the monitor's answer


def monitor_answer(req: Mapping_, mon: Mapping_, n: int, k: int, complete: bool = True) -> Dict[str, Any]:
    """The promotion monitor's own answer for a count outcome (the gate's code path).

    The caller states ``n`` resolved units and ``k`` violating among them; ``u`` and ``pl`` are
    written as 0 because this is a stated hypothetical or a report over resolved counts, never
    bundle evidence (a bundle must state both, see ``monitor_outcome_problem``)."""
    return evaluate_promotion_monitor(req, mon, {"n": n, "k": k, "u": 0, "pl": 0, "complete": complete})


def _decision(mon: Mapping_) -> Mapping_:
    decision = mon.get("decision")
    return decision if isinstance(decision, Mapping) else {}


def _frac(value: Any) -> Optional[Fraction]:
    try:
        return to_fraction(value)
    except RuntimeClosedError:
        return None


def _min_samples(mon: Mapping_) -> int:
    value = _decision(mon).get("min_samples", 1)
    return value if type(value) is int and value >= 1 else 1


@lru_cache(maxsize=512)
def _met_set_cached(kind: str, max_rate: str, confidence: str, budget: str, min_samples: int, n: int) -> Tuple[int, ...]:
    req: Dict[str, Any] = {"kind": kind}
    decision: Dict[str, Any] = {"min_samples": min_samples}
    if kind == "rate_bound":
        req["max_rate"] = max_rate
        decision["confidence"] = confidence
        decision["false_alarm_budget"] = budget
    mon = {"decision": decision}
    return tuple(k for k in range(n + 1) if monitor_answer(req, mon, n, k)["verdict"] == "MET")


def met_set(req: Mapping_, mon: Mapping_, n: int) -> Optional[Tuple[int, ...]]:
    """Every k in 0..n for which the monitor answers MET (breach checked first; empty below min_samples)."""
    kind = req.get("kind")
    if kind == "zero_tolerance":
        return _met_set_cached(kind, "", "", "", _min_samples(mon), n)
    if kind != "rate_bound":
        return None
    decision = _decision(mon)
    theta, conf, budget = _frac(req.get("max_rate")), _frac(decision.get("confidence")), _frac(decision.get("false_alarm_budget"))
    if theta is None or conf is None or budget is None or not (0 < theta < 1 and 0 < conf < 1 and 0 < budget < 1):
        return None
    return _met_set_cached(kind, str(theta), str(conf), str(budget), _min_samples(mon), n)


# ---------------------------------------------------------------- exact bounds and chances


def _cdf(n: int, k: int, p: Fraction) -> Fraction:
    """P[Bin(n, p) <= k], exact."""
    if k < 0:
        return Fraction(0)
    if k >= n:
        return Fraction(1)
    a, b = p.numerator, p.denominator
    total = sum(comb(n, i) * a**i * (b - a) ** (n - i) for i in range(k + 1))
    return Fraction(total, b**n)


def _dec(value: Fraction) -> Decimal:
    with localcontext(_CTX):
        return Decimal(value.numerator) / Decimal(value.denominator)


def _cmp(value: Decimal, threshold: Fraction, exact: Callable[[], Fraction]) -> int:
    """Sign of (value - threshold). ``value`` is a 100-digit approximation; when it lies within a guard band of the
    threshold the comparison is repeated in exact rational arithmetic, so the answer is always exact."""
    t = _dec(threshold)
    with localcontext(_CTX):
        diff = value - t
        guard = max(_GUARD * min(t, 1 - t) if 0 < t < 1 else _GUARD, _ABSOLUTE_GUARD)
        if abs(diff) > guard:
            return 1 if diff > 0 else -1
    e = exact()
    return (e > threshold) - (e < threshold)


def _cdf_dec(n: int, k: int, p: Fraction) -> Decimal:
    """P[Bin(n, p) <= k] to about 90 significant digits (a sum of k + 1 terms)."""
    if k < 0 or p >= 1 and k < n:
        return Decimal(0)
    if k >= n or p <= 0:
        return Decimal(1)
    with localcontext(_CTX):
        pd = _dec(p)
        q = 1 - pd
        term = q**n
        total = term
        ratio = pd / q
        for i in range(k):
            term = term * (n - i) / (i + 1) * ratio
            total += term
        return total


def _upper_tenths_no_failure(n: int, confidence: Fraction) -> int:
    """Smallest t with (1 - t/1000)^n <= 1 - confidence: a closed form, checked with integer powers near a boundary."""
    r = 1 - confidence
    with localcontext(_CTX):
        y = (1 - (_dec(r).ln() / n).exp()) * 1000
        nearest = int(y.to_integral_value())
        t = int(y.to_integral_value(rounding=ROUND_CEILING))
        near = abs(y - nearest) < _GUARD
    if not near:
        return min(max(t, 0), 1000)

    def holds(candidate: int) -> bool:
        return (1000 - candidate) ** n * r.denominator <= r.numerator * 1000**n

    t = min(max(nearest, 0), 1000)
    if holds(t):
        while t > 0 and holds(t - 1):
            t -= 1
    else:
        while t < 1000 and not holds(t):
            t += 1
    return t


def upper_bound_tenths(n: int, k: int, confidence: Fraction) -> Optional[int]:
    """Exact one-sided upper bound on the failure rate, rounded up to 0.1 pp, as tenths of a percent."""
    if n < 0 or not 0 <= k <= n:
        return None
    if k >= n:
        return 1000
    if k == 0:
        return _upper_tenths_no_failure(n, confidence)
    lo, hi = 0, 1000  # the smallest t with P[Bin(n, t/1000) <= k] <= 1 - confidence
    while lo < hi:
        mid = (lo + hi) // 2
        p = Fraction(mid, 1000)
        if _cmp(_cdf_dec(n, k, p), 1 - confidence, lambda: _cdf(n, k, p)) <= 0:
            hi = mid
        else:
            lo = mid + 1
    return lo


def lower_bound_tenths(n: int, k: int, budget: Fraction) -> Optional[int]:
    """Exact one-sided lower bound on the failure rate, rounded down to 0.1 pp, as tenths of a percent."""
    if n < 0 or not 0 <= k <= n:
        return None
    if k == 0:
        return 0
    lo, hi = 0, 1000  # the largest t with P[Bin(n, t/1000) >= k] <= budget, i.e. P[Bin <= k - 1] >= 1 - budget
    while lo < hi:
        mid = (lo + hi + 1) // 2
        p = Fraction(mid, 1000)
        if _cmp(_cdf_dec(n, k - 1, p), 1 - budget, lambda: _cdf(n, k - 1, p)) >= 0:
            lo = mid
        else:
            hi = mid - 1
    return lo


def met_max(req: Mapping_, mon: Mapping_, n: int) -> Optional[int]:
    """Largest k for which the monitor answers MET, or -1 when none does (None: no such monitor).

    The MET set is always {0, ..., K}: the lower tail P[Bin(n, theta) <= k] grows with k, and the breach test
    (k >= 1 and P[Bin(n, theta) >= k] < alpha, checked first) fails from some k on. So K is found by walking up
    from k = 0 and stopping at the first k that is not MET; ``met_set`` is the same set found by asking the monitor
    for every k, and the tests compare the two.
    """
    kind = req.get("kind")
    m = _min_samples(mon)
    if kind == "zero_tolerance":
        return 0 if n >= m else -1
    if kind != "rate_bound":
        return None
    decision = _decision(mon)
    theta, conf, budget = _frac(req.get("max_rate")), _frac(decision.get("confidence")), _frac(decision.get("false_alarm_budget"))
    if theta is None or conf is None or budget is None or not (0 < theta < 1 and 0 < conf < 1 and 0 < budget < 1):
        return None
    if n < m:
        return -1
    met_limit, breach_limit = 1 - conf, 1 - budget
    best = -1
    with localcontext(_CTX):
        td = _dec(theta)
        q = 1 - td
        ratio = td / q
        term = q**n
        cdf = term
        previous = Decimal(0)
        k = 0
        while k < n:
            if _cmp(cdf, met_limit, lambda: _cdf(n, k, theta)) > 0:
                break
            if k >= 1 and _cmp(previous, breach_limit, lambda: _cdf(n, k - 1, theta)) > 0:
                break
            best = k
            previous = cdf
            term = term * (n - k) / (k + 1) * ratio
            cdf = cdf + term
            k += 1
    return best


def _joint_max(req: Mapping_, mons: Sequence[Mapping_], n: int) -> Optional[int]:
    maxima = [met_max(req, mon, n) for mon in mons]
    if not maxima or any(v is None for v in maxima):
        return None
    return min(maxima)  # type: ignore[type-var]


def chance_tenths(req: Mapping_, mons: Sequence[Mapping_], n: int, p: Fraction) -> Optional[int]:
    """The chance that every monitor answers MET at true rate p, in tenths of a percent (nearest, ties up)."""
    top = _joint_max(req, mons, n)
    if top is None:
        return None
    if top < 0:
        return 0
    value = _cdf_dec(n, top, p)
    with localcontext(_CTX):
        scaled = value * 1000 + Decimal("0.5")
        floor = scaled.to_integral_value(rounding=ROUND_FLOOR)
        frac = scaled - floor
        if _GUARD < frac < 1 - _GUARD:
            return int(floor)
    return _tenths(_cdf(n, top, p))


def chance_at_least(req: Mapping_, mons: Sequence[Mapping_], n: int, p: Fraction, threshold: Fraction) -> Optional[bool]:
    top = _joint_max(req, mons, n)
    if top is None:
        return None
    if top < 0:
        return False
    return _cmp(_cdf_dec(n, top, p), threshold, lambda: _cdf(n, top, p)) >= 0


def pass_chance(req: Mapping_, mon: Mapping_, n: int, p: Fraction) -> Optional[Fraction]:
    """P[the monitor answers MET | n examples, true failure rate p], summed over the exact MET set."""
    ks = met_set(req, mon, n)
    if ks is None:
        return None
    return sum((comb(n, k) * p**k * (1 - p) ** (n - k) for k in ks), Fraction(0))


def joint_pass_chance(req: Mapping_, mons: Sequence[Mapping_], n: int, p: Fraction) -> Optional[Fraction]:
    """P[every monitor answers MET] when all read the same n: the sum over the intersection of their MET sets."""
    sets = [met_set(req, mon, n) for mon in mons]
    if not sets or any(s is None for s in sets):
        return None
    common = set(sets[0]).intersection(*[set(s) for s in sets[1:]])  # type: ignore[arg-type]
    return sum((comb(n, k) * p**k * (1 - p) ** (n - k) for k in common), Fraction(0))


def stated_rates(req: Mapping_) -> Optional[Tuple[Fraction, Fraction]]:
    """The two true rates the report fixes: theta/2 and theta (rate_bound), 1 % and 5 % (zero_tolerance)."""
    if req.get("kind") == "zero_tolerance":
        return Fraction(1, 100), Fraction(5, 100)
    if req.get("kind") == "rate_bound":
        theta = _frac(req.get("max_rate"))
        if theta is not None and 0 < theta < 1:
            return theta / 2, theta
    return None


def bound_parameters(req: Mapping_, mon: Mapping_) -> Optional[Tuple[Fraction, Fraction]]:
    """(confidence, false-alarm budget) used for the printed bounds; zero_tolerance uses the 0.95 / 0.05 convention."""
    if req.get("kind") == "zero_tolerance":
        return _ZERO_TOLERANCE_CONFIDENCE, _ZERO_TOLERANCE_BUDGET
    if req.get("kind") == "rate_bound":
        decision = _decision(mon)
        conf, budget = _frac(decision.get("confidence")), _frac(decision.get("false_alarm_budget"))
        if conf is not None and budget is not None and 0 < conf < 1 and 0 < budget < 1:
            return conf, budget
    return None


# ---------------------------------------------------------------- formatting


def _tenths(value: Fraction) -> int:
    """Nearest tenth of a percent of a fraction (ties up)."""
    return int((value * 1000 + Fraction(1, 2)).__floor__())


def fmt_tenths(t: Optional[int]) -> str:
    return "-" if t is None else f"{t // 10}.{t % 10}%"


def exact_percent(value: Fraction, one_decimal: bool) -> str:
    """The exact percentage of a fraction, with no rounding.

    The decimal expansion is as short as it can be; with ``one_decimal`` a whole number keeps one digit (10.0),
    and without it does not (5). A value with no finite decimal expansion prints as a ratio of integers.
    """
    v = value * 100
    num, den = v.numerator, v.denominator
    scale = 0
    while 10**scale % den:
        scale += 1
        if scale > 64:
            return f"{num}/{den}"
    whole, frac = divmod(num * 10**scale // den, 10**scale)
    text = f"{whole}.{frac:0{scale}d}" if scale else str(whole)
    return text + ".0" if one_decimal and not scale else text


def fmt_chance(chance: Optional[Fraction], rate: Fraction) -> str:
    if chance is None:
        return "-"
    return f"{fmt_tenths(_tenths(chance))}@{exact_percent(rate, False)}%"


def fmt_limit(req: Mapping_) -> str:
    if req.get("kind") == "zero_tolerance":
        return "0"
    theta = _frac(req.get("max_rate")) if req.get("kind") == "rate_bound" else None
    return "-" if theta is None else exact_percent(theta, True) + "%"


def _chances(req: Mapping_, mons: Sequence[Mapping_], n: Optional[int]) -> Tuple[str, str]:
    rates = stated_rates(req)
    if rates is None or n is None or n < 0:
        return "-", "-"
    out = []
    for p in rates:
        t = chance_tenths(req, mons, n, p)
        out.append("-" if t is None else f"{fmt_tenths(t)}@{exact_percent(p, False)}%")
    return out[0], out[1]


def chances_text(req: Mapping_, mon: Mapping_, n: Optional[int]) -> Tuple[str, str]:
    """(pass_good, pass_limit) for one monitor at n examples; ("-", "-") only where no chance applies."""
    return _chances(req, [mon], n)


def joint_chances_text(req: Mapping_, mons: Sequence[Mapping_], n: Optional[int]) -> Tuple[str, str]:
    return _chances(req, mons, n)


def smallest_n_reaching(req: Mapping_, mons: Sequence[Mapping_], start: int) -> Optional[int]:
    """Smallest n >= start (up to PLANNING_N_LIMIT) whose pass chance at the good rate is at least 80 %.

    The chance is not monotone in n, so a found n promises nothing for larger counts.
    """
    rates = stated_rates(req)
    if rates is None:
        return None
    from .binomial import binomial_cdf_exact

    try:
        for n in range(max(start, 1), PLANNING_N_LIMIT + 1):
            if chance_at_least(req, mons, n, rates[0], PLANNING_TARGET):
                return n
    finally:
        binomial_cdf_exact.cache_clear()
    return None


def best_bound_text(req: Mapping_, mon: Mapping_, n: Optional[int]) -> str:
    """Upper bound if every one of n examples passes, rounded up to 0.1 pp."""
    params = bound_parameters(req, mon)
    if params is None or n is None or n < 0:
        return "-"
    return fmt_tenths(upper_bound_tenths(n, 0, params[0]))


# ---------------------------------------------------------------- one monitor, with observations (gate)


def _counts(result: Mapping_) -> Tuple[Optional[int], Optional[int]]:
    counts = result.get("counts")
    if not isinstance(counts, Mapping):
        return None, None
    n, k = counts.get("n"), counts.get("k")
    return (n if type(n) is int and n >= 0 else None), (k if type(k) is int and k >= 0 else None)


def monitor_minimum(req: Mapping_, mon: Mapping_) -> Optional[int]:
    from .realizations import MinimumNotComputable, _monitor_minimum

    try:
        return _monitor_minimum(dict(req), dict(mon))
    except MinimumNotComputable:
        return None


def monitor_report(req: Optional[Mapping_], mon: Mapping_, result: Mapping_) -> Dict[str, str]:
    """The per-monitor fields the gate adds to its evidence (string values)."""
    name = mon.get("requirement")
    n, k = _counts(result)
    if req is None:
        return {
            "requirement": name if isinstance(name, str) else "-", "limit": "-", "upper_bound": "-", "lower_bound": "-",
            "minimum": "-", "pass_good": "-", "pass_limit": "-", "requirement_verdict": requirement_verdict(result, n, None),
        }
    minimum = monitor_minimum(req, mon)
    upper = lower = "-"
    params = bound_parameters(req, mon)
    if params is not None and n is not None and k is not None and k <= n:
        upper = fmt_tenths(upper_bound_tenths(n, k, params[0]))
        lower = fmt_tenths(lower_bound_tenths(n, k, params[1]))
    good, limit = chances_text(req, mon, n)
    return {
        "requirement": name if isinstance(name, str) else "-",
        "limit": fmt_limit(req),
        "upper_bound": upper,
        "lower_bound": lower,
        "minimum": "-" if minimum is None else str(minimum),
        "pass_good": good,
        "pass_limit": limit,
        "requirement_verdict": requirement_verdict(result, n, minimum),
    }


GATE_COLUMNS = (
    "requirement", "monitor", "blocks", "n", "k", "limit", "upper_bound", "lower_bound",
    "minimum", "pass_good", "pass_limit", "verdict",
)


def gate_table(module: Mapping_, monitors_evidence: Mapping_) -> str:
    """The per-Requirement table of ``tvl-ci-gate``: one row per monitor, plus ``*`` when a Requirement has several."""
    reqs = {r["name"]: r for r in (module.get("requirements") or []) if isinstance(r, Mapping) and isinstance(r.get("name"), str)}
    mons = {m["name"]: m for m in (module.get("monitors") or []) if isinstance(m, Mapping) and isinstance(m.get("name"), str)}
    groups: Dict[str, List[Tuple[str, Mapping_]]] = {}
    for name, result in monitors_evidence.items():
        groups.setdefault(str(result.get("requirement", "-")), []).append((name, result))
    table: List[List[str]] = [list(GATE_COLUMNS)]
    for rname, items in groups.items():
        req = reqs.get(rname)
        group_rows: List[List[str]] = []
        for name, result in items:
            n, k = _counts(result)
            blocks = "false" if result.get("blocks_promotion", True) is False else "true"
            group_rows.append([
                rname, name, blocks, "-" if n is None else str(n), "-" if k is None else str(k),
                str(result.get("limit", "-")), str(result.get("upper_bound", "-")), str(result.get("lower_bound", "-")),
                str(result.get("minimum", "-")), str(result.get("pass_good", "-")), str(result.get("pass_limit", "-")),
                str(result.get("requirement_verdict", "-")),
            ])
        table.extend(group_rows)
        if len(items) > 1:
            ns = {row[3] for row in group_rows}
            ks = {row[4] for row in group_rows}
            minima = [int(row[8]) for row in group_rows if row[8].isdigit()]
            same_n = len(ns) == 1 and next(iter(ns)) != "-"
            good = limit = "-"
            if req is not None and same_n and all(name in mons for name, _ in items):
                good, limit = joint_chances_text(req, [mons[name] for name, _ in items], int(next(iter(ns))))
            table.append([
                rname, "*", "true" if any(row[2] == "true" for row in group_rows) else "false",
                next(iter(ns)) if len(ns) == 1 else "-", next(iter(ks)) if len(ks) == 1 else "-",
                group_rows[0][5], "-", "-", str(max(minima)) if minima else "-", good, limit,
                join_requirement_verdicts([row[11] for row in group_rows]),
            ])
    return render_table(table)


def render_table(table: Sequence[Sequence[str]]) -> str:
    widths = [max(len(r[i]) for r in table) for i in range(len(table[0]))]
    return "\n".join("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(r)).rstrip() for r in table)


def planning_note(name: str, req: Mapping_, mons: Sequence[Tuple[Mapping_, Optional[int]]], n: int) -> Optional[str]:
    """One note line for a Requirement whose chance of passing at the good rate is below 80 %, else None.

    ``mons`` holds each promotion monitor with its minimum. The bound printed is that of the monitor with the largest minimum.
    A search for a larger count that reaches 80 % stops at PLANNING_N_LIMIT, and the note says so in words.
    """
    rates = stated_rates(req)
    if rates is None or n < 0 or not mons:
        return None
    monitors = [m for m, _ in mons]
    good = rates[0]
    if chance_at_least(req, monitors, n, good, PLANNING_TARGET) is not False:
        return None
    setter, minimum = max(mons, key=lambda pair: -1 if pair[1] is None else pair[1])
    small = minimum is not None and n < minimum
    at = minimum if small else n
    assert at is not None

    def percent(t: Optional[int]) -> str:
        return fmt_tenths(t)[:-1] + " %"

    against = ""
    if req.get("kind") == "rate_bound":
        against = f" against limit {exact_percent(_frac(req.get('max_rate')) or Fraction(0), False)} %"
    bound = best_bound_text(req, setter, n).rstrip("%")
    text = (
        f"{name}: {'design too small to pass' if small else 'design is small'}: {n} Holdout examples, "
        f"best-case upper bound {bound} %{against}; "
    )
    if small:
        text += f"{minimum} is the least that can be met, and "
    text += f"a true {exact_percent(good, False)} % failure rate passes {percent(chance_tenths(req, monitors, at, good))} of the time at {at}"
    first = smallest_n_reaching(req, monitors, at)
    if first is not None and first > at:
        text += f" and {percent(chance_tenths(req, monitors, first, good))} at {first}"
    elif first is None:
        if req.get("kind") == "zero_tolerance":
            text += "; no larger count reaches 80 %"  # the chance (1 - p)^n only falls as n grows
        elif at >= PLANNING_N_LIMIT:
            text += f"; counts above {PLANNING_N_LIMIT} were not searched for one that reaches 80 %"
        else:
            text += f"; no count from {at} to {PLANNING_N_LIMIT} reaches 80 %"
    return text
