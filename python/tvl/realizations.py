"""Static realization analysis (RFC 0013 sections 2.4 to 2.6).

One pure function, :func:`analyze_realizations`, computes the report rows, the
diagnostics and the notes of a module. ``tvl.lints`` takes the diagnostics and
``tvl-lint --realizations`` takes all three, so the lint and the report cannot
disagree. Nothing here reads the gate, the measurement bundle or any runtime
state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Any, Dict, List, Optional, Set, Tuple

Issue = Dict[str, Any]
Row = Dict[str, Any]

REALIZATION_VERSIONS = frozenset({"1.8", "1.9"})  # 1.8 constructs hold for 1.9 as well
PARTS = ("implementation", "checker", "examples")
STATES = ("realized", "not_realized", "too_few_examples", "-")
REPORT_COLUMNS = (
    "requirement",
    "monitor",
    "limit_form",
    "blocks",
    "realization",
    "impl",
    "checker",
    "tuning",
    "holdout",
    "minimum",
    "limit",
    "best_bound",
    "pass_good",
    "pass_limit",
    "state",
    "verdict",
    "missing_part",
)

_RUNTIME_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\Z")
_CODE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*\Z")
_DATASET_RE = re.compile(r"^[A-Za-z0-9._:/@+-]{1,256}\Z")
_CODE_IDENT_MAX = 128
_REALIZATION_KEYS = {"name", "requirement", "status", "implementation", "checker", "examples"}


def _is_int(value: Any) -> bool:
    return type(value) is int


def _is_count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _fraction(value: Any) -> Optional[Fraction]:
    from .lints import _to_exact_fraction

    return _to_exact_fraction(value)


class MinimumNotComputable(ArithmeticError):
    """The exact minimum cannot be decided within the documented work limit (never a guessed number)."""


# An exact power comparison is only needed when the logarithm estimate lies within _BORDER of an integer;
# it is refused beyond this many bits of the larger operand (about 16 MiB).
_EXACT_POWER_BIT_LIMIT = 1 << 27
_BORDER_DECIMAL = Decimal("1e-20")


def minimum_rate_bound_examples(max_rate: Fraction, confidence: Fraction) -> Optional[int]:
    """Smallest n with (1 - max_rate)^n <= 1 - confidence, exactly (RFC 0013 2.6).

    n* = ceil(ln(1 - confidence) / ln(1 - max_rate)). The quotient is bounded with correctly rounded
    decimal logarithms at a precision chosen from the sizes of the inputs; when it is farther than
    1e-20 from an integer, the ceiling is certain. Otherwise the neighbouring candidate is decided by
    an exact integer comparison. Returns None outside 0 < max_rate < 1 and 0 < confidence < 1; raises
    MinimumNotComputable if the exact comparison would exceed the work limit. No floats are involved.
    """
    if not (0 < max_rate < 1 and 0 < confidence < 1):
        return None
    alpha = 1 - confidence
    keep = 1 - max_rate

    def holds(n: int) -> bool:
        # (keep.num/keep.den)^n <= alpha.num/alpha.den  <=>  keep.num^n * alpha.den <= alpha.num * keep.den^n
        if n * max(keep.denominator.bit_length(), alpha.denominator.bit_length()) > _EXACT_POWER_BIT_LIMIT:
            raise MinimumNotComputable("the exact minimum needs a power comparison beyond the work limit")
        return keep.numerator**n * alpha.denominator <= alpha.numerator * keep.denominator**n

    digits = max(len(str(v)) for v in (alpha.numerator, alpha.denominator, keep.numerator, keep.denominator))
    with localcontext() as ctx:
        ctx.prec = 60 + 4 * digits
        log_alpha = Decimal(alpha.numerator).ln() - Decimal(alpha.denominator).ln()
        log_keep = Decimal(keep.numerator).ln() - Decimal(keep.denominator).ln()
        quotient = log_alpha / log_keep
        nearest = int(quotient.to_integral_value())
        gap = abs(quotient - nearest)
        estimate = int(quotient.to_integral_value(rounding="ROUND_CEILING"))
    if gap > _BORDER_DECIMAL:
        return max(estimate, 1)
    # within 1e-20 of an integer k: the minimum is k or k + 1 (k >= 1 because alpha < 1)
    k = max(nearest, 1)
    return k if holds(k) else k + 1


@dataclass
class RealizationAnalysis:
    """Result of :func:`analyze_realizations`."""

    applies: bool
    rows: List[Row] = field(default_factory=list)
    issues: List[Issue] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def exit_status(self) -> int:
        """1 when a blocking requirement is not realized or an error diagnostic exists, else 0."""
        if any(row["blocking"] and row["state"] not in ("realized", "-") for row in self.rows):
            return 1
        return 1 if any(issue["severity"] == "error" for issue in self.issues) else 0


def uses_realization_surface(doc: Dict[str, Any]) -> bool:
    """True when the module uses a construct that needs tvl_version 1.8 (RFC 0013 3)."""
    if not isinstance(doc, dict):
        return False
    if "realizations" in doc:
        return True
    evaluation_set = doc.get("evaluation_set")
    if isinstance(evaluation_set, dict) and any(key in evaluation_set for key in ("version", "examples", "holdout")):
        return True
    requirements = doc.get("requirements")
    reqs = [r for r in requirements if isinstance(r, dict)] if isinstance(requirements, list) else []
    for req in reqs:
        if "blocks_promotion" in req:
            return True
        violation = req.get("violation")
        if req.get("kind") == "zero_tolerance" and isinstance(violation, dict) and "checker" in violation:
            return True
        aggregate = req.get("aggregate")
        if isinstance(aggregate, dict) and aggregate.get("metric") == "latency_ms":
            return True
    by_name = {r.get("name"): r for r in reqs}
    monitors = doc.get("monitors")
    for mon in monitors if isinstance(monitors, list) else []:
        if not isinstance(mon, dict) or mon.get("phase") != "promotion":
            continue
        req = by_name.get(mon.get("requirement"))
        if isinstance(req, dict) and req.get("kind") == "aggregate_bound":
            return True
    return False


def _issue(
    code: str,
    message: str,
    path: List[Any],
    severity: str,
    requirement: Optional[str] = None,
    missing_part: Optional[List[str]] = None,
    **extra: Any,
) -> Issue:
    issue: Issue = {"code": code, "message": message, "path": path, "severity": severity}
    if requirement is not None:
        issue["requirement"] = requirement
    if missing_part is not None:
        issue["missing_part"] = list(missing_part)
    issue.update(extra)
    return issue


def _checker_ok(checker: Any) -> bool:
    if not isinstance(checker, str):
        return False
    from .lints import _CATALOGUE_CHECKERS, _CUSTOMER_CHECKER_RE

    return checker in _CATALOGUE_CHECKERS or bool(_CUSTOMER_CHECKER_RE.match(checker))


def _implementation_entry(entry: Any, tvar_names: Set[str]) -> Tuple[str, Optional[str]]:
    """Classify one implementation entry: ('valid'|'unknown_variable'|'invalid_code'|'shape', key)."""
    if not isinstance(entry, dict):
        return "shape", None
    keys = set(entry)
    if keys == {"variable"}:
        value = entry["variable"]
        if isinstance(value, str) and _CODE_IDENT_RE.match(value) and value in tvar_names:
            return "valid", "variable"
        return "unknown_variable", "variable"
    if keys == {"code"}:
        value = entry["code"]
        if isinstance(value, str) and len(value) <= _CODE_IDENT_MAX and _CODE_IDENT_RE.match(value):
            return "valid", "code"
        return "invalid_code", "code"
    return "shape", None


def _promotion_monitors(doc: Dict[str, Any]) -> Dict[str, List[Tuple[int, Dict[str, Any]]]]:
    out: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    monitors = doc.get("monitors")
    for idx, mon in enumerate(monitors if isinstance(monitors, list) else []):
        if isinstance(mon, dict) and mon.get("phase") == "promotion" and isinstance(mon.get("requirement"), str):
            out.setdefault(mon["requirement"], []).append((idx, mon))
    return out


def _monitor_minimum(req: Dict[str, Any], mon: Dict[str, Any]) -> Optional[int]:
    """Minimum k of one promotion monitor (RFC 0013 2.6); None when the monitor gives no example minimum."""
    kind = req.get("kind")
    decision = mon.get("decision") if isinstance(mon.get("decision"), dict) else {}
    min_samples = decision.get("min_samples")
    samples = min_samples if _is_int(min_samples) and min_samples >= 1 else 1
    if kind == "zero_tolerance":
        return samples
    if kind == "rate_bound":
        theta = _fraction(req.get("max_rate"))
        confidence = _fraction(decision.get("confidence"))
        if theta is None or confidence is None:
            return samples
        n_star = minimum_rate_bound_examples(theta, confidence)
        return samples if n_star is None else max(n_star, samples)
    return None


def _form(req: Dict[str, Any]) -> str:
    """'checker', 'predicate', 'aggregate' or 'none' (RFC 0013 2.1 table)."""
    kind = req.get("kind")
    if kind == "aggregate_bound":
        return "aggregate"
    if kind in ("rate_bound", "zero_tolerance"):
        violation = req.get("violation")
        return "checker" if isinstance(violation, dict) and "checker" in violation else "predicate"
    return "none"


def analyze_realizations(doc: Dict[str, Any]) -> RealizationAnalysis:
    """Compute rows, diagnostics and notes for a module (RFC 0013 2.5, 2.6).

    The realized rule and every realization diagnostic apply only to a module that declares
    ``tvl_version: "1.8"`` or later (1.9 included). For any other module the rows are listed with state ``-``.
    """
    applies = isinstance(doc, dict) and doc.get("tvl_version") in REALIZATION_VERSIONS
    analysis = RealizationAnalysis(applies=applies)
    if not isinstance(doc, dict):
        return analysis
    requirements = doc.get("requirements")
    reqs: List[Tuple[int, Dict[str, Any]]] = [
        (i, r) for i, r in enumerate(requirements if isinstance(requirements, list) else [])
        if isinstance(r, dict) and isinstance(r.get("name"), str)
    ]
    req_by_name: Dict[str, Dict[str, Any]] = {}
    req_index: Dict[str, int] = {}
    for i, r in reqs:
        req_by_name.setdefault(r["name"], r)
        req_index.setdefault(r["name"], i)
    promo = _promotion_monitors(doc)
    raw = doc.get("realizations")
    zs: List[Tuple[int, Dict[str, Any]]] = [
        (i, z) for i, z in enumerate(raw if isinstance(raw, list) else []) if isinstance(z, dict)
    ]
    by_req: Dict[str, List[Tuple[int, Dict[str, Any]]]] = {}
    for i, z in zs:
        if isinstance(z.get("requirement"), str):
            by_req.setdefault(z["requirement"], []).append((i, z))

    issues = analysis.issues
    evaluation_set = doc.get("evaluation_set") if isinstance(doc.get("evaluation_set"), dict) else {}
    holdout = evaluation_set.get("holdout") if isinstance(evaluation_set.get("holdout"), dict) else None
    holdout_declared = holdout is not None

    def blocks(req: Dict[str, Any]) -> bool:
        return req.get("blocks_promotion") is not False

    def eow(req: Dict[str, Any]) -> str:
        return "error" if blocks(req) else "info"

    def examples_of(z: Dict[str, Any]) -> Tuple[int, int]:
        ex = z.get("examples")
        if not isinstance(ex, dict):
            return 0, 0
        tuning = ex.get("tuning")
        hold = ex.get("holdout")
        return (tuning if _is_count(tuning) else 0), (hold if _is_count(hold) else 0)

    if applies:
        tvar_names = {
            e["name"]
            for block in ("tvars", "cvars")
            for e in (doc.get(block) if isinstance(doc.get(block), list) else [])
            if isinstance(e, dict) and isinstance(e.get("name"), str)
        }
        other_names = {
            e["name"]
            for block in ("tvars", "cvars", "policies", "composites")
            for e in (doc.get(block) if isinstance(doc.get(block), list) else [])
            if isinstance(e, dict) and isinstance(e.get("name"), str)
        }
        # dataset identifiers (2.3)
        for path, dataset in (
            (["evaluation_set", "dataset"], evaluation_set.get("dataset") if "dataset" in evaluation_set else None),
            (["evaluation_set", "holdout", "dataset"], holdout.get("dataset") if holdout is not None and "dataset" in holdout else None),
        ):
            if dataset is None:
                continue
            if not (isinstance(dataset, str) and _DATASET_RE.fullmatch(dataset)):
                issues.append(_issue(
                    "evaluation_set_dataset_not_identifier",
                    "dataset must be an identifier or URI matching ^[A-Za-z0-9._:/@+-]{1,256}$ (no whitespace)",
                    path, "error",
                ))
        # shape and reference checks, one pass over the Realizations (2.4)
        seen_names: Set[str] = set()
        seen_reqs: Set[str] = set()
        for i, z in zs:
            base: List[Any] = ["realizations", i]
            if set(z) - _REALIZATION_KEYS:
                issues.append(_issue("runtime_invalid_profile", "Unknown realization field", base, "error"))
            name = z.get("name")
            if not isinstance(name, str) or not _RUNTIME_IDENT_RE.match(name):
                issues.append(_issue("runtime_invalid_profile", "Realization name must be a runtime identifier", base + ["name"], "error"))
            else:
                if name in seen_names:
                    issues.append(_issue("realization_duplicate_name", "Two Realizations share a name", base + ["name"], "error"))
                elif name in other_names:
                    issues.append(_issue("runtime_name_collision", "Realization name collides with an existing declaration", base + ["name"], "error"))
                seen_names.add(name)
            rname = z.get("requirement")
            req = req_by_name.get(rname) if isinstance(rname, str) else None
            if not isinstance(rname, str) or not _RUNTIME_IDENT_RE.match(rname):
                issues.append(_issue("runtime_invalid_profile", "Realization requirement must be a runtime identifier", base + ["requirement"], "error"))
            elif req is None:
                issues.append(_issue("realization_unknown_requirement", "Realization names no requirement", base + ["requirement"], "error", requirement=rname, missing_part=[]))
            elif rname in seen_reqs:
                issues.append(_issue("realization_duplicate", "Two Realizations name one requirement", base + ["requirement"], "error", requirement=rname, missing_part=[]))
            if isinstance(rname, str):
                seen_reqs.add(rname)
            if "status" in z and z["status"] not in ("confirmed", "stale"):
                issues.append(_issue("runtime_unknown_kind", "Expected realization status: confirmed, stale", base + ["status"], "error"))
            impl = z.get("implementation")
            if "implementation" in z and not isinstance(impl, list):
                issues.append(_issue("runtime_invalid_profile", "implementation must be a list", base + ["implementation"], "error"))
            for j, entry in enumerate(impl if isinstance(impl, list) else []):
                verdict, _ = _implementation_entry(entry, tvar_names)
                epath = base + ["implementation", j]
                if verdict == "shape":
                    issues.append(_issue("runtime_invalid_profile", "An implementation entry has exactly one of variable or code", epath, "error", requirement=rname if isinstance(rname, str) else None))
                elif verdict == "unknown_variable":
                    issues.append(_issue("realization_unknown_variable", "variable resolves to no tvars or cvars name", epath + ["variable"], "error", requirement=rname if isinstance(rname, str) else None))
                elif verdict == "invalid_code":
                    issues.append(_issue("realization_invalid_code_ident", "code must be a dotted identifier of at most 128 characters", epath + ["code"], "error", requirement=rname if isinstance(rname, str) else None))
            checker = z.get("checker")
            if "checker" in z and not _checker_ok(checker):
                issues.append(_issue("realization_invalid_checker", "checker must be a catalogue id or customer:<ident>", base + ["checker"], "error", requirement=rname if isinstance(rname, str) else None))
            if (req is not None and _form(req) == "checker" and isinstance(req.get("violation"), dict)
                    and z.get("checker") is not None and z.get("checker") != req["violation"].get("checker")):
                issues.append(_issue(
                    "realization_checker_mismatch", "checker differs from the checker of the requirement's violation predicate",
                    base + ["checker"], "error", requirement=rname, missing_part=["checker"],
                ))
            examples = z.get("examples")
            if "examples" in z:
                if not isinstance(examples, dict) or set(examples) - {"tuning", "holdout"} or any(not _is_count(v) for v in examples.values()):
                    issues.append(_issue("runtime_invalid_profile", "examples must be an object with non-negative integer tuning and holdout counts", base + ["examples"], "error"))
                else:
                    for partition, total in (("tuning", evaluation_set.get("examples")), ("holdout", holdout.get("examples") if holdout else None)):
                        if partition in examples and _is_count(total) and examples[partition] > total:
                            issues.append(_issue(
                                "realization_examples_exceed_partition",
                                f"{partition} count is above the partition total",
                                base + ["examples", partition], "error",
                                requirement=rname if isinstance(rname, str) else None, partition=partition,
                                have=examples[partition], total=total,
                            ))
            if req is not None and req.get("kind") == "aggregate_bound":
                for key in ("checker", "examples"):
                    if key in z:
                        issues.append(_issue(
                            "realization_unexpected_examples",
                            f"{key} must be absent on an aggregate_bound requirement; its Metric is aggregate.metric",
                            base + [key], "error", requirement=rname, missing_part=[],
                        ))

    # sealed warning: one per promotion monitor, whether or not its requirement resolves (2.5)
    if applies and (holdout is None or holdout.get("sealed") is not True):
        all_monitors = doc.get("monitors")
        for midx, mon in enumerate(all_monitors if isinstance(all_monitors, list) else []):
            if isinstance(mon, dict) and mon.get("phase") == "promotion":
                mreq = mon.get("requirement")
                issues.append(_issue(
                    "holdout_not_sealed",
                    "the holdout is not declared sealed: it must be fixed before any search",
                    ["monitors", midx], "warning",
                    requirement=mreq if isinstance(mreq, str) else mon.get("name") if isinstance(mon.get("name"), str) else None,
                    missing_part=[],
                ))

    # rows, realized rule and evidence rule, per requirement (2.5, 2.6)
    inventory: List[Tuple[str, str, int]] = []
    no_holdout_rows: List[Row] = []
    for ridx, req in reqs:
        name = req["name"]
        form = _form(req)
        monitors = promo.get(name, [])
        needs = applies and bool(monitors) and form != "none"
        blocking = blocks(req) and needs
        z_list = by_req.get(name, [])
        z = z_list[0][1] if len(z_list) == 1 else None
        row: Row = {
            "requirement": name,
            "limit_form": req.get("kind"),
            "blocks": "true" if blocks(req) else "false",
            "realization": z["name"] if z is not None and isinstance(z.get("name"), str) else "-",
            "impl": "-",
            "checker": "-",
            "tuning": "-",
            "holdout": "-",
            "minimum": "-",
            "state": "-",
            "missing_part": "-",
            "blocking": blocking,
            "missing_parts": [],
        }
        if z is not None:
            impl = z.get("implementation")
            row["impl"] = len(impl) if isinstance(impl, list) else 0
        if form == "predicate":
            row["checker"] = "predicate"
        elif form == "aggregate":
            aggregate = req.get("aggregate")
            row["checker"] = aggregate.get("metric") if isinstance(aggregate, dict) and isinstance(aggregate.get("metric"), str) else "-"
        elif z is not None and isinstance(z.get("checker"), str):
            row["checker"] = z["checker"]
        if z is not None and form in ("checker", "predicate"):
            row["tuning"], row["holdout"] = examples_of(z)
        minimum: Optional[int] = None
        setter: Optional[str] = None
        if needs and form in ("checker", "predicate"):
            for mi, mon in monitors:
                try:
                    value = _monitor_minimum(req, mon)
                except MinimumNotComputable:
                    issues.append(_issue(
                        "realization_minimum_not_computable",
                        "the smallest holdout size for this monitor cannot be computed exactly within the work limit",
                        ["monitors", mi], "error", requirement=name, missing_part=["examples"],
                    ))
                    continue
                if value is not None and (minimum is None or value > minimum):
                    minimum, setter = value, mon.get("name")
            if minimum is not None:
                row["minimum"] = minimum
        analysis.rows.append(row)
        if not needs:
            continue

        sev = eow(req)
        rpath: List[Any] = ["requirements", ridx]
        if not holdout_declared:
            no_holdout_rows.append(row)
            issues.append(_issue(
                "realization_holdout_not_declared",
                "a requirement with a promotion monitor needs evaluation_set.holdout in a 1.8 module",
                rpath, sev, requirement=name, missing_part=["examples"],
            ))
        if req.get("kind") == "zero_tolerance":
            for midx, mon in monitors:
                decision = mon.get("decision")
                if not (isinstance(decision, dict) and _is_int(decision.get("min_samples")) and decision["min_samples"] >= 1):
                    issues.append(_issue(
                        "realization_min_samples_required",
                        "a zero_tolerance promotion monitor must declare decision.min_samples",
                        ["monitors", midx, "decision"], sev, requirement=name, missing_part=["examples"],
                    ))
        if form == "checker" and isinstance(req.get("violation"), dict):
            inventory.append((req["violation"].get("checker"), name, ridx))

        applicable = [p for p in PARTS if not (p == "checker" and form != "checker") and not (p == "examples" and form == "aggregate")]
        if len(z_list) > 1:
            row["state"] = "not_realized"
            continue
        if z is None or z.get("status") != "confirmed":
            stale = z is not None
            issues.append(_issue(
                "requirement_not_realized",
                "its Realization is stale" if stale else "no Realization names the requirement; missing " + ", ".join(applicable),
                rpath, sev, requirement=name, missing_part=[] if stale else applicable,
            ))
            row["state"] = "not_realized"
            row["missing_parts"] = [] if stale else applicable
            row["missing_part"] = "-" if stale else ",".join(applicable)
            continue

        zi = z_list[0][0]
        zpath: List[Any] = ["realizations", zi]
        missing: Set[str] = set()
        too_short = False
        impl = z.get("implementation")
        valid = [e for e in (impl if isinstance(impl, list) else []) if _implementation_entry(e, tvar_names)[0] == "valid"]
        if not valid:
            missing.add("implementation")
            issues.append(_issue(
                "realization_missing_implementation",
                "implementation is absent, empty or has no valid reference",
                zpath + ["implementation"], sev, requirement=name, missing_part=["implementation"],
            ))
        if form == "checker":
            expected = req["violation"].get("checker")
            actual = z.get("checker")
            if "checker" not in z or actual is None:
                missing.add("checker")
                issues.append(_issue(
                    "realization_missing_checker", "checker is absent on a checker-based requirement",
                    zpath + ["checker"], "error", requirement=name, missing_part=["checker"],
                ))
            elif actual != expected:
                missing.add("checker")  # mismatch itself is reported in the per-Realization pass
        elif form == "predicate" and "checker" in z:
            missing.add("checker")
            issues.append(_issue(
                "realization_checker_mismatch", "checker is present but the requirement's predicate decides each example",
                zpath + ["checker"], "error", requirement=name, missing_part=["checker"],
            ))
        if form != "aggregate":
            tuning, hold = examples_of(z)
            if tuning < 1:
                missing.add("examples")
                issues.append(_issue(
                    "realization_no_tuning_examples", "tuning count is 0 or absent",
                    zpath + ["examples", "tuning"], sev, requirement=name, missing_part=["examples"],
                ))
            if not holdout_declared:
                missing.add("examples")
            elif minimum is not None and hold < minimum:
                too_short = True
                issues.append(_issue(
                    "realization_too_few_examples",
                    f"holdout has {hold} examples, below the minimum {minimum} set by monitor '{setter}'",
                    zpath + ["examples", "holdout"], sev, requirement=name, missing_part=["examples"],
                    partition="holdout", have=hold, minimum=minimum, monitor=setter,
                    monitor_count=len(monitors),
                ))
        row["missing_parts"] = [p for p in PARTS if p in missing or (p == "examples" and too_short)]
        row["missing_part"] = ",".join(row["missing_parts"]) or "-"
        if not row["missing_parts"]:
            row["state"] = "realized"
        elif too_short and not missing:
            row["state"] = "too_few_examples"
        else:
            row["state"] = "not_realized"

    # a requirement without a declared Holdout is never realized, whatever its limit form (2.3)
    for row in no_holdout_rows:
        parts = set(row["missing_parts"]) | {"examples"}
        row["missing_parts"] = [p for p in PARTS if p in parts]
        row["missing_part"] = ",".join(row["missing_parts"])
        row["state"] = "not_realized"

    # checker inventory (2.5)
    if applies:
        named = {
            z["checker"] for _, z in zs
            if isinstance(z.get("checker"), str) and z.get("status") == "confirmed"
        }  # RFC-0013 open: a stale Realization is read as not naming its checker.
        reported: Set[str] = set()
        for checker, name, ridx in inventory:
            if checker in named or checker in reported:
                continue
            reported.add(checker)
            issues.append(_issue(
                "checker_not_realized", "a checker of the violation predicate is named by no confirmed Realization",
                ["requirements", ridx, "violation", "checker"], "error", requirement=name, missing_part=["checker"],
            ))
    analysis.rows = _expand_rows(analysis, req_by_name, promo)
    return analysis


def _expand_rows(
    analysis: RealizationAnalysis,
    req_by_name: Dict[str, Dict[str, Any]],
    promo: Dict[str, List[Tuple[int, Dict[str, Any]]]],
) -> List[Row]:
    """One row per (requirement, promotion monitor), plus ``*`` when a requirement has several (RFC 0014 3).

    Also appends the planning notes. A file has no observations, so a verdict here is only
    ``design_too_small``, ``not_shown`` or ``-``.
    """
    from . import requirement_verdict as rv

    out: List[Row] = []
    for base in analysis.rows:
        name = base["requirement"]
        req = req_by_name.get(name) or {}
        monitors = [m for _, m in promo.get(name, [])]
        counted = req.get("kind") in ("rate_bound", "zero_tolerance")
        n = base["holdout"] if _is_int(base["holdout"]) else None
        shows = analysis.applies and counted and bool(monitors)
        verdicted = shows and n is not None and base["state"] in ("realized", "too_few_examples")
        blank = {"minimum": base["minimum"], "limit": "-", "best_bound": "-", "pass_good": "-", "pass_limit": "-", "verdict": "-"}
        if not monitors:
            out.append({**base, "monitor": "-", **blank})
            continue
        rows: List[Row] = []
        minima: List[Optional[int]] = []
        for mon in monitors:
            try:
                minimum = _monitor_minimum(req, mon) if counted else None
            except MinimumNotComputable:
                minimum = None
            minima.append(minimum)
            row: Row = {**base, "monitor": mon.get("name") if isinstance(mon.get("name"), str) else "-", **blank}
            row["minimum"] = "-" if minimum is None else minimum
            if shows:
                row["limit"] = rv.fmt_limit(req)
                if n is not None:
                    row["best_bound"] = rv.best_bound_text(req, mon, n)
                    row["pass_good"], row["pass_limit"] = rv.chances_text(req, mon, n)
                if verdicted:
                    row["verdict"] = rv.lint_verdict(n, minimum)  # type: ignore[arg-type]
            rows.append(row)
        out.extend(rows)
        if len(rows) > 1:
            known = [m for m in minima if m is not None]
            star: Row = {**base, "monitor": "*", **blank}
            star["minimum"] = max(known) if known else "-"
            if shows:
                star["limit"] = rv.fmt_limit(req)
                if n is not None:
                    star["pass_good"], star["pass_limit"] = rv.joint_chances_text(req, monitors, n)
                if verdicted:
                    star["verdict"] = rv.join_requirement_verdicts([r["verdict"] for r in rows])
            out.append(star)
        if verdicted and n is not None:
            note = rv.planning_note(name, req, list(zip(monitors, minima)), n)
            if note:
                analysis.notes.append(note)
    return out


def realized_holdout_counts(doc: Dict[str, Any]) -> Dict[str, int]:
    """Holdout count of every realized, non-metered requirement of a 1.8 module (RFC 0013 2.7).

    The gate binds the ``n`` of each promotion monitor of these requirements to the count. A
    metered (``aggregate_bound``) requirement has no examples and is absent from the result, as is
    every requirement whose state is not ``realized``. Modules below 1.8 give an empty result.
    """
    analysis = analyze_realizations(doc)
    if not analysis.applies:
        return {}
    return {
        row["requirement"]: row["holdout"]
        for row in analysis.rows
        if row["state"] == "realized" and _is_int(row["holdout"])
    }


def format_report(analysis: RealizationAnalysis) -> str:
    """Render the text report of ``tvl-lint --realizations`` (RFC 0013 2.5, 2.10)."""
    lines: List[str] = []
    table = [list(REPORT_COLUMNS)] + [[str(row[c]) for c in REPORT_COLUMNS] for row in analysis.rows]
    widths = [max(len(r[i]) for r in table) for i in range(len(REPORT_COLUMNS))]
    for r in table:
        lines.append("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(r)).rstrip())
    tail: List[str] = []
    for issue in analysis.issues:
        parts = []
        if "requirement" in issue:
            parts.append(f"requirement={issue['requirement']}")
        for key in ("partition", "have", "total", "minimum"):
            if key in issue:
                parts.append(f"{key}={issue[key]}")
        if issue.get("monitor_count", 1) > 1 and "monitor" in issue:
            parts.append(f"monitor={issue['monitor']}")
        if "missing_part" in issue:
            parts.append("missing_part=" + (",".join(issue["missing_part"]) or "-"))
        if "requirement" not in issue:
            parts.append("path=" + (".".join(str(p) for p in issue["path"]) or "<root>"))
        tail.append(f"{issue['severity']:<5}  {issue['code']}  " + " ".join(parts))
    tail.extend(f"note   {note}" for note in analysis.notes)
    if tail:
        lines.append("")
        lines.extend(tail)
    lines.append(f"exit status: {analysis.exit_status()}")
    return "\n".join(lines)
