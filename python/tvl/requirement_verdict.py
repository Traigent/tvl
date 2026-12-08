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

from fractions import Fraction
from functools import lru_cache
from math import comb
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .canonical import RuntimeClosedError, to_fraction
from .promotion_monitor import evaluate_promotion_monitor

VERDICTS = ("met", "not_met", "design_too_small", "not_shown")
# Numbers are derived only for counts up to this size; larger counts keep their verdict and print "-".
DERIVED_N_LIMIT = 2000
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
    """The promotion monitor's own answer for a count outcome (the gate's code path)."""
    return evaluate_promotion_monitor(req, mon, {"n": n, "k": k, "complete": complete})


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


def upper_bound_tenths(n: int, k: int, confidence: Fraction) -> Optional[int]:
    """Exact one-sided upper bound on the failure rate, rounded up to 0.1 pp, as tenths of a percent."""
    if n < 1 or not 0 <= k <= n:
        return None
    if k >= n:
        return 1000
    lo, hi = 0, 1000  # the smallest t with P[Bin(n, t/1000) <= k] <= 1 - confidence
    while lo < hi:
        mid = (lo + hi) // 2
        if _cdf(n, k, Fraction(mid, 1000)) <= 1 - confidence:
            hi = mid
        else:
            lo = mid + 1
    return lo


def lower_bound_tenths(n: int, k: int, budget: Fraction) -> Optional[int]:
    """Exact one-sided lower bound on the failure rate, rounded down to 0.1 pp, as tenths of a percent."""
    if n < 1 or not 0 <= k <= n:
        return None
    if k == 0:
        return 0
    lo, hi = 0, 1000  # the largest t with P[Bin(n, t/1000) >= k] <= budget
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if 1 - _cdf(n, k - 1, Fraction(mid, 1000)) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return lo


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


def fmt_chance(chance: Optional[Fraction], rate: Fraction) -> str:
    if chance is None:
        return "-"
    label = f"{float(rate * 100):g}"
    return f"{fmt_tenths(_tenths(chance))}@{label}%"


def fmt_limit(req: Mapping_) -> str:
    if req.get("kind") == "zero_tolerance":
        return "0"
    theta = _frac(req.get("max_rate")) if req.get("kind") == "rate_bound" else None
    return "-" if theta is None else fmt_tenths(_tenths(theta))


def chances_text(req: Mapping_, mon: Mapping_, n: Optional[int]) -> Tuple[str, str]:
    """(pass_good, pass_limit) for one monitor at n examples, or ("-", "-")."""
    rates = stated_rates(req)
    if rates is None or n is None or not 0 <= n <= DERIVED_N_LIMIT:
        return "-", "-"
    return tuple(fmt_chance(pass_chance(req, mon, n, p), p) for p in rates)  # type: ignore[return-value]


def joint_chances_text(req: Mapping_, mons: Sequence[Mapping_], n: Optional[int]) -> Tuple[str, str]:
    rates = stated_rates(req)
    if rates is None or n is None or not 0 <= n <= DERIVED_N_LIMIT:
        return "-", "-"
    return tuple(fmt_chance(joint_pass_chance(req, mons, n, p), p) for p in rates)  # type: ignore[return-value]


def smallest_n_reaching(req: Mapping_, mons: Sequence[Mapping_], start: int) -> Optional[int]:
    """Smallest n >= start whose pass chance at the good rate is at least 80 % (not monotone in n: promises nothing beyond)."""
    rates = stated_rates(req)
    if rates is None:
        return None
    from .binomial import binomial_cdf_exact

    try:
        for n in range(max(start, 1), PLANNING_N_LIMIT + 1):
            chance = joint_pass_chance(req, mons, n, rates[0]) if len(mons) > 1 else pass_chance(req, mons[0], n, rates[0])
            if chance is not None and chance >= PLANNING_TARGET:
                return n
    finally:
        binomial_cdf_exact.cache_clear()
    return None


def best_bound_text(req: Mapping_, mon: Mapping_, n: Optional[int]) -> str:
    """Upper bound if every one of n examples passes, rounded up to 0.1 pp."""
    params = bound_parameters(req, mon)
    if params is None or n is None or not 1 <= n <= DERIVED_N_LIMIT:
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
    if params is not None and n is not None and k is not None and 1 <= n <= DERIVED_N_LIMIT and k <= n:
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


def _pct(value: Fraction) -> str:
    return f"{float(value * 100):g}"


def planning_note(name: str, req: Mapping_, mons: Sequence[Tuple[Mapping_, Optional[int]]], n: int) -> Optional[str]:
    """One note line for a Requirement whose chance of passing at the good rate is below 80 %, else None.

    ``mons`` holds each promotion monitor with its minimum. The bound printed is that of the monitor with the largest minimum.
    """
    rates = stated_rates(req)
    if rates is None or not 1 <= n <= DERIVED_N_LIMIT or not mons:
        return None
    monitors = [m for m, _ in mons]
    good_rate = rates[0]
    chance = joint_pass_chance(req, monitors, n, good_rate) if len(monitors) > 1 else pass_chance(req, monitors[0], n, good_rate)
    if chance is None or chance >= PLANNING_TARGET:
        return None
    setter, minimum = max(mons, key=lambda pair: -1 if pair[1] is None else pair[1])
    bound = best_bound_text(req, setter, n)
    against = ""
    if req.get("kind") == "rate_bound":
        against = f" against limit {_pct(_frac(req.get('max_rate')) or Fraction(0))} %"  # type: ignore[arg-type]
    head = f"{name}: "
    small = minimum is not None and n < minimum
    at = minimum if small else n
    first = smallest_n_reaching(req, monitors, at)
    text = (
        f"{head}{'design too small to pass' if small else 'design is small'}: {n} Holdout examples, "
        f"best-case upper bound {bound.rstrip('%')} %{against}; "
    )
    if small:
        text += f"{minimum} is the least that can be met, and "
    text += f"a true {_pct(good_rate)} % failure rate passes {fmt_tenths(_tenths(chance if not small else _chance_at(req, monitors, at, good_rate)))[:-1]} % of the time at {at}"
    if first is not None and first > at:
        reach = joint_pass_chance(req, monitors, first, good_rate) if len(monitors) > 1 else pass_chance(req, monitors[0], first, good_rate)
        text += f" and {fmt_tenths(_tenths(reach))[:-1]} % at {first}"  # type: ignore[arg-type]
    return text


def _chance_at(req: Mapping_, monitors: Sequence[Mapping_], n: int, p: Fraction) -> Fraction:
    value = joint_pass_chance(req, monitors, n, p) if len(monitors) > 1 else pass_chance(req, monitors[0], n, p)
    return value if value is not None else Fraction(0)
