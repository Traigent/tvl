"""TVL Promotion Gate - Statistical decision logic for configuration promotion.

This module implements ε-Pareto dominance testing with:
- Non-inferiority tests (Welch's or paired t-test)
- Superiority tests
- Multiple-testing adjustment (Holm/Bonferroni/BH) on superiority and inferiority families
- TOST equivalence for banded objectives
- Clopper-Pearson confidence intervals for chance constraints over violation rates
"""
from __future__ import annotations

import math
import numbers
from dataclasses import replace, dataclass, field
from fractions import Fraction
from typing import Any, Dict, List, Optional, Tuple, Union

from .errors import ParseError, SchemaError
from .gate_numerics import (
    band_edges,
    exact,
    paired_moments,
    sample_moments,
    sqrt_float,
    t_statistic,
    to_float,
    variance_is_degenerate,
)
from .promotion_join import join_promotion_decisions

# Statistical functions - we use math for basic operations,
# but scipy is required for proper t-distribution and beta functions
try:
    from scipy import stats as scipy_stats
    SCIPY_AVAILABLE = True
except ImportError:
    scipy_stats = None  # type: ignore
    SCIPY_AVAILABLE = False


Decision = Tuple[str, Dict[str, Any]]


@dataclass
class ObjectiveSpec:
    """Specification for an objective from the TVL module."""
    name: str
    direction: str  # "maximize" or "minimize"
    epsilon: float  # min_effect threshold
    band: Optional[Dict[str, Any]] = None  # For banded objectives
    metric_ref: Optional[str] = None  # Stable evaluator metric identifier


@dataclass
class ObjectiveResult:
    """Result of statistical testing for a single objective."""
    name: str
    test_type: str  # "welch" or "paired"
    n_incumbent: int
    n_candidate: int
    mean_incumbent: float | None  # None only when the arm states no mean (code set)
    mean_candidate: float | None
    delta: float | None  # candidate - incumbent
    std_pooled: Optional[float]
    t_statistic: Optional[float]
    df: Optional[float]
    p_value_noninf: float
    p_value_super: float
    p_value_inferior: float = 1.0
    adjusted_p_noninf: Optional[float] = None
    adjusted_p_super: Optional[float] = None
    adjusted_p_inferior: Optional[float] = None
    epsilon: float = 0.0
    verdict: str = "inconclusive"  # "superior", "noninferior", "inferior", "inconclusive"


@dataclass
class _MissingEvidenceResult(ObjectiveResult):
    """Inconclusive standard-objective result whose arm has no entry (tvl#262)."""
    code: str = "missing_statistical_evidence"


@dataclass
class BandedResult:
    """Result of TOST testing for a banded objective."""
    name: str
    test_type: str = "tost"
    n: int = 0
    mean: float = 0.0
    std: float = 0.0
    ci_lower: float = 0.0
    ci_upper: float = 0.0
    band_lower: float = 0.0
    band_upper: float = 0.0
    p_value_lower: float = 1.0
    p_value_upper: float = 1.0
    verdict: str = "inconclusive"  # "in_band", "out_of_band", "inconclusive"


@dataclass
class ChanceResult:
    """Result of Clopper-Pearson testing for a chance constraint."""
    name: str
    violations: int
    trials: int
    observed_rate: float
    ci_lower: float
    ci_upper: float
    threshold: float
    confidence: float
    verdict: str  # "pass", "fail", or "error" (undefined check, e.g. zero_trials)
    reason: str = ""
    code: str = ""  # error code when verdict == "error"


@dataclass
class PromotionEvidence:
    """Complete evidence bundle for a promotion decision."""
    per_objective: Dict[str, Union[ObjectiveResult, BandedResult]] = field(default_factory=dict)
    chance_constraints: Dict[str, ChanceResult] = field(default_factory=dict)
    promotion_monitors: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    all_noninferior: bool = False
    any_superior: bool = False
    all_bands_pass: bool = True
    any_band_out_of_band: bool = False
    all_chance_pass: bool = True
    chance_error_codes: List[str] = field(default_factory=list)
    adjustment_method: str = "none"
    fdr_controlled_at: Optional[float] = None
    decision_reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """Convert evidence to dictionary for serialization."""
        out: Dict[str, Any] = {
            "per_objective": {
                k: _result_to_dict(v) for k, v in self.per_objective.items()
            },
            "chance_constraints": {
                k: _chance_to_dict(v) for k, v in self.chance_constraints.items()
            },
            "summary": {
                "all_noninferior": self.all_noninferior,
                "any_superior": self.any_superior,
                "all_bands_pass": self.all_bands_pass,
                "any_band_out_of_band": self.any_band_out_of_band,
                "all_chance_pass": self.all_chance_pass,
                "adjustment_method": self.adjustment_method,
                "fdr_controlled_at": self.fdr_controlled_at,
                "decision_reason": self.decision_reason,
            },
        }
        if self.chance_error_codes:
            out["summary"]["chance_error_codes"] = list(self.chance_error_codes)
        if self.promotion_monitors:
            out["promotion_monitors"] = dict(self.promotion_monitors)
        return out


def _result_to_dict(r: Union[ObjectiveResult, BandedResult]) -> Dict[str, Any]:
    """Convert ObjectiveResult or BandedResult to dict."""
    if isinstance(r, BandedResult):
        return {
            "test_type": r.test_type,
            "n": r.n,
            "mean": r.mean,
            "std": r.std,
            "ci_lower": r.ci_lower,
            "ci_upper": r.ci_upper,
            "band_lower": r.band_lower,
            "band_upper": r.band_upper,
            "p_value_lower": r.p_value_lower,
            "p_value_upper": r.p_value_upper,
            "verdict": r.verdict,
        }
    out = {
        "test_type": r.test_type,
        "n_incumbent": r.n_incumbent,
        "n_candidate": r.n_candidate,
        "mean_incumbent": r.mean_incumbent,
        "mean_candidate": r.mean_candidate,
        "delta": r.delta,
        "std_pooled": r.std_pooled,
        "t_statistic": r.t_statistic,
        "df": r.df,
        "p_value_noninf": r.p_value_noninf,
        "p_value_super": r.p_value_super,
        "p_value_inferior": r.p_value_inferior,
        "adjusted_p_noninf": r.adjusted_p_noninf,
        "adjusted_p_super": r.adjusted_p_super,
        "adjusted_p_inferior": r.adjusted_p_inferior,
        "epsilon": r.epsilon,
        "verdict": r.verdict,
    }
    if isinstance(r, _MissingEvidenceResult):
        out["code"] = r.code
    return out


def _chance_to_dict(c: ChanceResult) -> Dict[str, Any]:
    """Convert ChanceResult to dict."""
    out = {
        "violations": c.violations,
        "trials": c.trials,
        "observed_rate": c.observed_rate,
        "ci_lower": c.ci_lower,
        "ci_upper": c.ci_upper,
        "threshold": c.threshold,
        "confidence": c.confidence,
        "verdict": c.verdict,
        "reason": c.reason,
    }
    if c.code:
        out["code"] = c.code
    return out


def epsilon_pareto_gate(
    incumbent: Dict[str, Any],
    candidate: Dict[str, Any],
    policy: Dict[str, Any],
    objectives: Optional[List[Dict[str, Any]]] = None,
    *,
    requirements: Optional[List[Dict[str, Any]]] = None,
    monitors: Optional[List[Dict[str, Any]]] = None,
) -> Decision:
    """Perform ε-Pareto dominance testing with statistical rigor.

    Args:
        incumbent: Measurement bundle for incumbent configuration
        candidate: Measurement bundle for candidate configuration
        policy: promotion_policy from TVL module
        objectives: List of objective specifications from module

    This is the statistical part of Definition 9.11 (Acceptable and StatDominates). It does not
    check ``Valid`` (the candidate's configuration), the evidence identity or the configuration
    digest: ``tvl-ci-gate`` does that before it calls this function.

    A direct caller must run, before the call and in this order (a non-empty result means no call):

    1. ``load_configuration`` and ``load_measurement`` (or the schema checks) for the configuration and both bundles;
    2. ``tvl.configuration.candidate_validity_issues(module, config, candidate)``: domains, constraints,
       derived preconditions, ``module_id`` and the configuration digest;
    3. ``tvl.measurement.evidence_identity_issues`` for each bundle: the ``evaluation`` block and ``module_id``;
    4. ``tvl.measurement.prepare_measurement_bundle`` for each bundle and ``pair_readiness_issues``:
       readiness, including the binding of a promotion monitor's ``n`` to the Holdout count of the
       Realization (``realization_count_mismatch``). Without it, ``R4_gate.n = 13`` against a realized
       Holdout count of 12 is promoted.

    The function itself refuses malformed evidence (``SchemaError``) and a band alpha that is not above 0
    and below 0.5, or a ``min_effect`` that is not a mapping, has no entry for a standard objective,
    or holds a value that is not a finite number (``ParseError``).

    Raises:
        SchemaError: an objective entry is not in the canonical form (a closed object holding
            either ``samples`` or ``mean``/``std``/``n``), the two arms of one objective use
            different forms, or ``paired: true`` lacks equal-length samples. No statistic is
            computed and no decision is returned.

    Returns:
        Tuple of (decision, evidence) where decision is one of:
        - "Promote": Candidate passes all non-inferiority tests and at least one superiority
        - "Reject": Evidence demonstrates regression beyond the allowed margin
        - "NoDecision": Insufficient evidence to promote or reject
        - "Error": A check is undefined (e.g. ``zero_trials``); neither Reject nor NoDecision
    """
    require_scipy()

    alpha = policy.get("alpha", 0.05)
    min_effects = policy.get("min_effect", {})
    if not isinstance(min_effects, dict):
        raise ParseError("promotion_policy.min_effect must map each objective name to a finite number")
    adjust = policy.get("adjust", "holm")
    chance_constraints = policy.get("chance_constraints", [])

    # Parse objectives
    obj_specs = _parse_objectives(objectives or [], min_effects)
    _check_band_alphas(obj_specs, alpha)

    # Get measurement values
    inc_objectives = incumbent.get("objective_values", {})
    cand_objectives = candidate.get("objective_values", {})
    # RFC 0015 2.4: evidence that is not in the canonical form is refused before any statistic.
    cand_chance = candidate.get("chance_outcomes", {})
    check_evidence(
        obj_specs, chance_constraints, monitors, requirements,
        incumbent=incumbent, candidate=candidate,
    )

    evidence = PromotionEvidence()
    evidence.adjustment_method = adjust

    super_pvalues, inferior_pvalues = _test_all_objectives(
        evidence, obj_specs, inc_objectives, cand_objectives, alpha
    )
    _apply_pvalue_adjustment(evidence, super_pvalues, inferior_pvalues, adjust, alpha)
    _assign_objective_verdicts(evidence, alpha)
    _test_all_chance_constraints(evidence, chance_constraints, cand_chance)
    _test_promotion_monitors(evidence, candidate, requirements, monitors)

    # Make decision
    decision, reason = _make_decision(evidence)
    evidence.decision_reason = reason

    return (decision, evidence.to_dict())


def _test_all_objectives(
    evidence: PromotionEvidence,
    obj_specs: List[ObjectiveSpec],
    inc_objectives: Dict[str, Any],
    cand_objectives: Dict[str, Any],
    alpha: float,
) -> Tuple[List[Tuple[str, float]], List[Tuple[str, float]]]:
    """Test each objective into ``evidence``; return the standard objectives' p-values."""
    super_pvalues: List[Tuple[str, float]] = []
    inferior_pvalues: List[Tuple[str, float]] = []
    for spec in obj_specs:
        if spec.band is not None:
            # Banded objective - use TOST. An objective missing on either arm is missing evidence.
            if cand_objectives.get(spec.name) is None:
                result = BandedResult(name=spec.name, verdict="inconclusive")
            else:
                result = _test_banded_objective(spec, cand_objectives.get(spec.name), alpha)
                if inc_objectives.get(spec.name) is None and result.verdict == "in_band":
                    # Without the incumbent's evidence a band is never shown: an out-of-band
                    # estimate still rejects, but nothing promotes on the candidate alone.
                    result = replace(result, verdict="inconclusive")
            evidence.per_objective[spec.name] = result
            # A band contributes to Promote only when it is proven in-band.
            # A genuine out-of-band point estimate is a hard Reject; an
            # under-powered/inconclusive band is neither Promote nor Reject
            # (spec 5.3 / test matrix "TOST fail (power)" -> NoDecision).
            if result.verdict != "in_band":
                evidence.all_bands_pass = False
            if result.verdict == "out_of_band":
                evidence.any_band_out_of_band = True
        else:
            # Standard objective - use t-tests
            result = _test_objective(spec, inc_objectives.get(spec.name), cand_objectives.get(spec.name))
            evidence.per_objective[spec.name] = result
            super_pvalues.append((spec.name, result.p_value_super))
            inferior_pvalues.append((spec.name, result.p_value_inferior))
    return super_pvalues, inferior_pvalues


def _apply_pvalue_adjustment(
    evidence: PromotionEvidence,
    super_pvalues: List[Tuple[str, float]],
    inferior_pvalues: List[Tuple[str, float]],
    adjust: Any,
    alpha: float,
) -> None:
    """Record adjusted superiority/inferiority p-values on each standard objective.

    Superiority (at least one improvement) and inferiority (at least one
    regression) are both union claims. Apply the configured adjustment to
    both families. Non-inferiority remains an intersection-union test.
    """
    adjust_name = str(adjust).upper()
    if not super_pvalues or adjust_name == "NONE":
        return
    adjusted_super = _adjust_pvalues([p for _, p in super_pvalues], adjust_name)
    adjusted_inferior = _adjust_pvalues([p for _, p in inferior_pvalues], adjust_name)
    if adjust_name == "BH":
        evidence.fdr_controlled_at = alpha
    for i, (name, _) in enumerate(super_pvalues):
        obj_result = evidence.per_objective.get(name)
        if isinstance(obj_result, ObjectiveResult):
            obj_result.adjusted_p_super = adjusted_super[i]
            obj_result.adjusted_p_inferior = adjusted_inferior[i]


def _objective_verdict(obj_result: ObjectiveResult, alpha: float) -> str:
    """Non-inferiority (IUT) is unadjusted; the two union claims use adjusted
    p-values when adjustment is enabled."""
    p_inferior = (
        obj_result.adjusted_p_inferior
        if obj_result.adjusted_p_inferior is not None
        else obj_result.p_value_inferior
    )
    if p_inferior < alpha:
        return "inferior"
    if obj_result.p_value_noninf >= alpha:
        return "inconclusive"
    p_super = (
        obj_result.adjusted_p_super
        if obj_result.adjusted_p_super is not None
        else obj_result.p_value_super
    )
    if p_super < alpha:
        return "superior"
    return "noninferior"


def _assign_objective_verdicts(evidence: PromotionEvidence, alpha: float) -> None:
    all_noninf = True
    any_superior = False
    for obj_result in evidence.per_objective.values():
        if not isinstance(obj_result, ObjectiveResult):
            continue
        verdict = _objective_verdict(obj_result, alpha)
        obj_result.verdict = verdict
        if verdict in ("inferior", "inconclusive"):
            all_noninf = False
        elif verdict == "superior":
            any_superior = True

    evidence.all_noninferior = all_noninf
    evidence.any_superior = any_superior


def _test_all_chance_constraints(
    evidence: PromotionEvidence,
    chance_constraints: List[Dict[str, Any]],
    cand_chance: Dict[str, Any],
) -> None:
    for constraint in chance_constraints:
        name = constraint.get("name", "")
        threshold = constraint.get("threshold", 0.0)
        confidence = constraint.get("confidence", 0.95)
        outcome = cand_chance.get(name, {})
        result = _test_chance_constraint(name, outcome, threshold, confidence)
        evidence.chance_constraints[name] = result
        if result.verdict != "pass":
            evidence.all_chance_pass = False
        if result.verdict == "error":
            evidence.chance_error_codes.append(result.code)


def _test_promotion_monitors(
    evidence: PromotionEvidence,
    candidate: Dict[str, Any],
    requirements: Optional[List[Dict[str, Any]]],
    monitors: Optional[List[Dict[str, Any]]],
) -> None:
    # Evaluate opt-in TVL 1.3 promotion monitors when present (RFC 0003 §6.11, §11.3)
    promo_monitors = [
        m for m in (monitors or [])
        if isinstance(m, dict) and m.get("phase") == "promotion"
    ]
    if promo_monitors:
        from .promotion_monitor import evaluate_promotion_monitor

        reqs_by_name = {
            r["name"]: r for r in (requirements or [])
            if isinstance(r, dict) and isinstance(r.get("name"), str)
        }
        cand_mon_outcomes = candidate.get("monitor_outcomes") or {}
        for mon in promo_monitors:
            m_name = mon.get("name", "")
            req = reqs_by_name.get(mon.get("requirement", ""))
            outcome = cand_mon_outcomes.get(m_name)
            if req is not None and isinstance(outcome, dict):
                evidence.promotion_monitors[m_name] = evaluate_promotion_monitor(req, mon, outcome)
            else:
                evidence.promotion_monitors[m_name] = {
                    "verdict": "UNKNOWN",
                    "reason": "insufficient",
                    "mapped_decision": "NoDecision",
                    "counts": outcome or {},
                }
            from .requirement_verdict import monitor_report

            evidence.promotion_monitors[m_name].update(monitor_report(req, mon, evidence.promotion_monitors[m_name]))
            if req is not None and req.get("blocks_promotion") is False:
                # RFC 0013 2.2(3): evaluated and reported, left out of the promotion join.
                evidence.promotion_monitors[m_name]["blocks_promotion"] = False


def require_scipy() -> None:
    """Fail fast when the statistical runtime dependency is unavailable."""
    if not SCIPY_AVAILABLE:
        raise RuntimeError(
            "scipy is required for TVL promotion and chance-constraint evaluation. "
            "Install the runtime dependencies before using tvl-ci-gate."
        )


def evaluate_chance_constraint(
    name: str,
    outcome: Dict[str, Any],
    threshold: float,
    confidence: float,
) -> ChanceResult:
    """Public wrapper for the canonical violation-rate chance-constraint test."""
    require_scipy()
    return _test_chance_constraint(name, outcome, threshold, confidence)


_VALID_DIRECTIONS = {"maximize", "minimize"}


def _check_band_alphas(specs: List[ObjectiveSpec], policy_alpha: Any) -> None:
    """A band's alpha (its own, else the policy's) is greater than 0 and below 0.5.

    TOST passes when both one-sided p-values are below alpha. At alpha 0.5 or more a band can pass
    on a mean that sits exactly on an edge (p = 0.5 there), which the specification calls
    inconclusive, so the rule has no meaning there: the gate refuses before any statistic."""
    for spec in specs:
        if spec.band is None:
            continue
        band_alpha = spec.band.get("alpha", policy_alpha)
        if not _is_finite_real(band_alpha) or not 0 < band_alpha < 0.5:
            raise ParseError(f"Banded objective '{spec.name}' alpha must be greater than 0 and below 0.5")


def _parse_objectives(
    objectives: List[Dict[str, Any]],
    min_effects: Dict[str, float],
) -> List[ObjectiveSpec]:
    """Parse objective specifications from module.

    Fails closed on its own input: ``direction`` and ``name`` are the fields
    that orient every non-inferiority / superiority test, so an absent or
    out-of-enum ``direction`` (a typo, e.g. "maximise") is rejected rather
    than silently defaulted to "maximize" — a silent default here can invert
    the promotion verdict on paths that bypass schema validation (see
    ``tvl-ci-gate --policy`` and the public ``epsilon_pareto_gate`` API).
    """
    specs: List[ObjectiveSpec] = []
    for obj in objectives:
        name = obj.get("name")
        if not name:
            raise ParseError(
                f"Objective is missing a non-empty 'name': {obj!r}"
            )
        band = obj.get("band")
        direction = obj.get("direction")
        # Banded objectives (TOST equivalence) are tested via their band, not
        # a maximize/minimize direction, so direction is only required here
        # for the standard (non-banded) objective shape.
        if band is None and direction not in _VALID_DIRECTIONS:
            raise ParseError(
                f"Objective '{name}' has invalid direction {direction!r}; "
                f"expected one of {sorted(_VALID_DIRECTIONS)}"
            )
        # A missing entry is an error, not a margin of 0: the default hid a
        # forgotten or misspelt objective name and still returned a verdict.
        # A banded objective is tested by its band and has no min_effect.
        if band is None and name not in min_effects:
            raise ParseError(f"promotion_policy.min_effect has no entry for objective '{name}'")
        epsilon = min_effects.get(name, 0.0)
        if not _is_finite_real(epsilon):
            raise ParseError(f"min_effect of objective '{name}' must be a finite number")
        metric_ref = obj.get("metric_ref")
        specs.append(
            ObjectiveSpec(
                name=name,
                direction=direction,
                epsilon=epsilon,
                band=band,
                metric_ref=metric_ref,
            )
        )
    return specs


def _test_objective(
    spec: ObjectiveSpec,
    inc_data: Optional[Dict[str, Any]],
    cand_data: Optional[Dict[str, Any]],
) -> ObjectiveResult:
    """Perform t-tests for a standard objective.

    Each arm is read by ``arm_stats`` in exactly one form (RFC 0015 2.4). A missing entry
    is missing evidence; an entry in the wrong shape, two arms in different forms and
    ``paired`` without equal-length samples are rejected before any statistic by
    ``check_objective_evidence`` (the library gate calls it for every objective first).
    """
    inc_arm = arm_stats(inc_data, spec.name)
    cand_arm = arm_stats(cand_data, spec.name)
    if inc_arm is None or cand_arm is None:
        return _missing_evidence_result(spec, inc_arm, cand_arm)
    if inc_arm.form != cand_arm.form:
        raise _evidence_error([_issue(spec.name, "mixed_evidence_form", _MIXED_FORM_MESSAGE)])
    if inc_arm.form == "samples":
        paired = (cand_data or {}).get("paired", False)
        return _test_from_samples(spec, inc_arm.samples, cand_arm.samples, paired)
    return _test_from_stats(spec, inc_arm, cand_arm)


# ---------------------------------------------------------------------------
# Evidence form (RFC 0015 2.4): one closed form per objective entry, one reader.
# ---------------------------------------------------------------------------

_SAMPLES_KEYS = frozenset({"samples", "paired"})
_SUMMARY_KEYS = frozenset({"mean", "std", "n"})
_ENTRY_KEYS = _SAMPLES_KEYS | _SUMMARY_KEYS

_MIXED_FORM_MESSAGE = (
    "The incumbent and the candidate give this objective in different forms; "
    "both arms must use samples or both must use mean/std/n."
)
_PAIRED_MESSAGE = (
    "paired: true needs raw samples of equal length on both arms."
)


@dataclass(frozen=True)
class ArmStats:
    """The evidence of one arm of one objective, in the form its entry is written in."""

    form: str  # "samples" or "summary"
    n: int
    mean: float  # as stated (summary) or the mean rounded to a float (samples)
    std: Optional[float]  # None for a single sample: it has no standard deviation
    samples: Optional[Tuple[float, ...]] = None
    exact_mean: Fraction = Fraction(0)  # the mean of the decimals the entry is written as
    variance: Optional[Fraction] = None  # exact variance (ddof=1) of those decimals; None for a single sample


def _issue(name: Any, code: str, message: str) -> Dict[str, Any]:
    return {"objective": name, "path": name, "code": code, "message": message}


def _evidence_error(issues: List[Dict[str, Any]]) -> SchemaError:
    err = SchemaError("Objective evidence is not in the canonical form: " + "; ".join(i["message"] for i in issues))
    err.issues = issues  # type: ignore[attr-defined]
    return err


def _is_finite_real(x: Any) -> bool:
    """A finite real number that is not a boolean (a NumPy boolean included)."""
    if isinstance(x, bool) or type(x).__name__ == "bool_" or not isinstance(x, numbers.Real):
        return False
    try:
        return math.isfinite(float(x))
    except (OverflowError, TypeError, ValueError):
        return False


def _samples_list(samples: Any) -> Optional[List[Any]]:
    """``samples`` as a list when it is a list, a tuple or a NumPy array; otherwise None."""
    if hasattr(samples, "tolist") and hasattr(samples, "shape"):
        samples = samples.tolist()
    return list(samples) if isinstance(samples, (list, tuple)) else None


def entry_shape_problems(entry: Any) -> List[Tuple[Optional[str], str]]:
    """Why ``entry`` is not a canonical objective entry, as ``(field, message)``; empty when it is one.

    A canonical entry is a closed object of exactly one form: ``{samples, paired?}``
    (finite numbers, at least one) or ``{mean, std, n}`` (finite mean, finite std >= 0,
    integer n >= 2). ``field`` names the key the message is about, or is None when it is about
    the entry as a whole. Messages never repeat a value of the entry."""
    if not isinstance(entry, dict):
        return [(None, "The entry must be an object.")]
    problems: List[Tuple[Optional[str], str]] = []
    if any(key not in _ENTRY_KEYS for key in entry):
        problems.append((None, "The entry has a key that is not part of an objective entry."))
    has_samples = "samples" in entry
    stated = sorted(_SUMMARY_KEYS & entry.keys())
    if has_samples and stated:
        problems.append((None, "The entry mixes the samples form with mean/std/n; give exactly one form."))
        return problems
    if has_samples:
        problems.extend(_samples_form_problems(entry))
    elif stated:
        problems.extend(_summary_form_problems(entry))
    elif "paired" in entry:
        problems.append(("paired", "'paired' is only allowed with 'samples'."))
    else:
        problems.append((None, "The entry needs 'samples' or all of 'mean', 'std' and 'n'."))
    return problems


def _samples_form_problems(entry: Dict[str, Any]) -> List[Tuple[Optional[str], str]]:
    problems: List[Tuple[Optional[str], str]] = []
    samples = _samples_list(entry["samples"])
    if samples is None:
        problems.append(("samples", "'samples' must be an array of numbers."))
    elif not samples:
        problems.append(("samples", "'samples' must have at least one value."))
    elif not all(_is_finite_real(x) for x in samples):
        problems.append(("samples", "'samples' must contain only finite numbers."))
    if "paired" in entry and not isinstance(entry["paired"], bool):
        problems.append(("paired", "'paired' must be true or false."))
    return problems


def _summary_form_problems(entry: Dict[str, Any]) -> List[Tuple[Optional[str], str]]:
    problems: List[Tuple[Optional[str], str]] = []
    for key in sorted(_SUMMARY_KEYS - entry.keys()):
        problems.append((key, f"The summary form needs '{key}'."))
    if "paired" in entry:
        problems.append(("paired", "'paired' is only allowed with 'samples'."))
    if "mean" in entry and not _is_finite_real(entry["mean"]):
        problems.append(("mean", "'mean' must be a finite number."))
    if "std" in entry:
        std = entry["std"]
        if not _is_finite_real(std) or std < 0:
            problems.append(("std", "'std' must be a finite number >= 0."))
    if "n" in entry:
        n = entry["n"]
        if isinstance(n, bool) or not isinstance(n, numbers.Integral) or n < 2:
            problems.append(("n", "'n' must be an integer >= 2."))
    return problems


def arm_stats(entry: Any, name: Any = None) -> Optional[ArmStats]:
    """The evidence of one arm, or None when the arm has no entry (None).

    The one reader of an objective entry, for the readiness check and for the decision.
    A samples entry gives ``n`` = the sample count, ``mean`` = the sample mean and ``std`` =
    the sample standard deviation with ddof=1 (None for one sample). A summary entry gives
    its stated values. A statistic that is not part of the entry's form is never read, and
    nothing defaults to 0. An entry that is not canonical raises ``SchemaError``."""
    if entry is None:
        return None
    problems = entry_shape_problems(entry)
    if problems:
        raise _evidence_error([_issue(name, "invalid_objective_entry", message) for _field, message in problems])
    if "samples" in entry:
        samples = tuple(_samples_list(entry["samples"]))  # type: ignore[arg-type]
        exact_mean, variance = sample_moments(samples)
        std = sqrt_float(variance) if len(samples) > 1 else None
        return ArmStats(
            "samples", len(samples), to_float(exact_mean), std, samples, exact_mean,
            variance if len(samples) > 1 else None,
        )
    std_exact = exact(entry["std"])
    return ArmStats(
        "summary", int(entry["n"]), entry["mean"], entry["std"], None, exact(entry["mean"]), std_exact * std_exact
    )


def pair_evidence_issues(name: Any, inc_entry: Any, cand_entry: Any) -> List[Dict[str, Any]]:
    """Readiness issues that need both arms of one objective: ``mixed_evidence_form`` and
    ``paired_evidence_invalid``. Both entries must be present and canonical."""
    inc_form = "samples" if "samples" in inc_entry else "summary"
    cand_form = "samples" if "samples" in cand_entry else "summary"
    if inc_form != cand_form:
        return [_issue(name, "mixed_evidence_form", _MIXED_FORM_MESSAGE)]
    if cand_entry.get("paired") is True:
        if len(_samples_list(inc_entry["samples"]) or []) != len(_samples_list(cand_entry["samples"]) or []):
            return [_issue(name, "paired_evidence_invalid", _PAIRED_MESSAGE)]
    return []


_ABSENT = object()


def check_objective_evidence(
    objectives: List[ObjectiveSpec],
    inc_objectives: Dict[str, Any],
    cand_objectives: Dict[str, Any],
) -> None:
    """Reject non-canonical evidence before any statistic is computed (library path).

    Raises ``SchemaError`` with ``issues`` for an entry in the wrong shape, two arms of one
    objective in different forms, or ``paired: true`` without equal-length samples. A
    missing entry is not an error here: it is missing evidence, a ``NoDecision``."""
    issues: List[Dict[str, Any]] = []
    for spec in objectives:
        # An absent key is missing evidence; a key that is present with a null is a malformed entry.
        inc_entry = inc_objectives.get(spec.name, _ABSENT)
        cand_entry = cand_objectives.get(spec.name, _ABSENT)
        shape_ok = True
        for entry in (inc_entry, cand_entry):
            if entry is _ABSENT:
                shape_ok = False
                continue
            problems = entry_shape_problems(entry)
            if problems:
                shape_ok = False
                issues.extend(_issue(spec.name, "invalid_objective_entry", message) for _field, message in problems)
        if shape_ok:
            # RFC 0015 2.4 has no exception for a banded objective: both arms are in one form.
            issues.extend(pair_evidence_issues(spec.name, inc_entry, cand_entry))
    if issues:
        raise _evidence_error(issues)


_COUNT_MESSAGE = (
    "A count must be a non-negative integer, and violations may not exceed trials."
)
_MONITOR_COUNT_MESSAGE = (
    "A monitor outcome gives n, k, u and pl (non-negative integers, k at most n), "
    "and a boolean complete for a zero-tolerance requirement; an aggregate outcome gives n, sum and complete."
)


def _is_count(value: Any) -> bool:
    return type(value) is int and value >= 0


_MONITOR_KEYS = frozenset({"n", "k", "u", "pl", "complete"})
_AGGREGATE_KEYS = frozenset({"n", "sum", "complete"})
_CHANCE_KEYS = frozenset({"violations", "trials"})


def monitor_outcome_problem(kind: Any, outcome: Any) -> Optional[str]:
    """Why a monitor outcome is not evidence (None when it is). Nothing is defaulted: ``u``,
    ``pl`` and, for zero tolerance, ``complete`` must be stated. The shape is closed for each kind
    of requirement: an aggregate outcome is exactly ``n``, ``sum``, ``complete``; any other is ``n``,
    ``k``, ``u``, ``pl`` and (a boolean, required for zero tolerance) ``complete``; a key outside
    the shape is malformed. One function for the library and the command line."""
    if not isinstance(outcome, dict):
        return _MONITOR_COUNT_MESSAGE
    if kind == "aggregate_bound":
        ok = (
            _is_count(outcome.get("n")) and isinstance(outcome.get("sum"), str)
            and type(outcome.get("complete")) is bool and set(outcome) <= _AGGREGATE_KEYS
        )
        return None if ok else _MONITOR_COUNT_MESSAGE
    if not set(outcome) <= _MONITOR_KEYS:
        return _MONITOR_COUNT_MESSAGE
    if not all(_is_count(outcome.get(key)) for key in ("n", "k", "u", "pl")) or outcome["k"] > outcome["n"]:
        return _MONITOR_COUNT_MESSAGE
    if "complete" in outcome and type(outcome["complete"]) is not bool:
        return _MONITOR_COUNT_MESSAGE
    if kind == "zero_tolerance" and "complete" not in outcome:
        return _MONITOR_COUNT_MESSAGE
    return None


def chance_outcome_problem(outcome: Any, role: str = "candidate") -> Optional[str]:
    """Why a chance outcome that is present is not evidence. The shape is closed: ``violations``
    and ``trials``, no other key. ``violations`` is a count and may not exceed ``trials``. For the
    candidate, ``trials`` absent or 0 is the undefined check ``zero_trials`` (an Error decision),
    not handled here; ``trials`` that is stated is a count (``null`` is malformed). The incumbent's
    ``trials`` is stated and at least 1: its counts are validated, never evaluated."""
    if not isinstance(outcome, dict) or "violations" not in outcome or not set(outcome) <= _CHANCE_KEYS:
        return _COUNT_MESSAGE
    violations = outcome["violations"]
    if not _is_count(violations):
        return _COUNT_MESSAGE
    if "trials" not in outcome:
        return _COUNT_MESSAGE if role != "candidate" else None
    trials = outcome["trials"]
    if not _is_count(trials) or violations > trials or (role != "candidate" and trials < 1):
        return _COUNT_MESSAGE
    return None


def check_evidence(
    objectives: List[ObjectiveSpec],
    chance_constraints: List[Dict[str, Any]],
    monitors: Optional[List[Dict[str, Any]]],
    requirements: Optional[List[Dict[str, Any]]],
    *,
    incumbent: Dict[str, Any],
    candidate: Dict[str, Any],
) -> None:
    """Refuse malformed evidence before any statistic (library path, RFC 0015 2.4).

    Raises ``SchemaError`` with ``issues`` for: an objective entry in the wrong shape, two arms in
    different forms, ``paired`` without equal-length samples; an evidence name (objective, chance
    constraint, promotion monitor) the module does not declare (``unknown_evidence_name``); a chance
    or monitor count that is not a non-negative integer or that contradicts another
    (``violations`` above ``trials``, ``k`` above ``n``). A missing entry is not refused here:
    it is missing evidence, never a Promote.

    Every supplied declared outcome (chance constraint, promotion monitor) is validated in both
    bundles; only the duty to supply monitor evidence is the candidate's. An outcome that is present
    but empty is malformed, like any other count that is not stated. An evidence section that is not
    a mapping is refused (``malformed_evidence_section``)."""
    section_issues = [
        {"objective": section, "path": section, "code": "malformed_evidence_section",
         "message": "An evidence section is a mapping from names to entries."}
        for bundle in (incumbent, candidate)
        for section in ("objective_values", "chance_outcomes", "monitor_outcomes")
        if section in bundle and not isinstance(bundle[section], dict)
    ]
    if section_issues:
        raise _evidence_error(section_issues)
    try:
        check_objective_evidence(objectives, incumbent.get("objective_values", {}), candidate.get("objective_values", {}))
        issues: List[Dict[str, Any]] = []
    except SchemaError as err:
        issues = list(err.issues)  # type: ignore[attr-defined]
    promo = [m for m in (monitors or []) if isinstance(m, dict) and m.get("phase") == "promotion"]
    kinds = {r.get("name"): r.get("kind") for r in (requirements or []) if isinstance(r, dict)}
    declared = {
        "objective_values": {spec.name for spec in objectives},
        "chance_outcomes": {c.get("name") for c in chance_constraints if isinstance(c, dict)},
        "monitor_outcomes": {m.get("name") for m in promo},
    }
    for bundle in (incumbent, candidate):
        for section, names in declared.items():
            entries = bundle.get(section) or {}
            for name in entries:
                if name not in names:
                    issues.append({
                        "objective": name, "path": f"{section}.{name}", "code": "unknown_evidence_name",
                        "message": "The module does not declare this name.",
                    })
    for role, bundle in (("incumbent", incumbent), ("candidate", candidate)):
        for name, outcome in (bundle.get("chance_outcomes") or {}).items():
            if name in declared["chance_outcomes"] and chance_outcome_problem(outcome, role):
                issues.append({
                    "objective": name, "path": f"chance_outcomes.{name}", "code": "contradictory_counts",
                    "message": chance_outcome_problem(outcome, role),
                })
        outcomes = bundle.get("monitor_outcomes") or {}
        for mon in promo:
            name = mon.get("name")
            if name in outcomes:
                problem = monitor_outcome_problem(kinds.get(mon.get("requirement")), outcomes[name])
                if problem:
                    issues.append({
                        "objective": name, "path": f"monitor_outcomes.{name}", "code": "missing_monitor_counts",
                        "message": problem,
                    })
    if issues:
        raise _evidence_error(issues)


# Bound numerical zero by the input representation, rather than by an arbitrary relative
# tolerance. A variance of identical-but-rounded values (the paired differences 0.9 - 0.5
# repeated) is zero in the decimals the numbers are written as, and a variance that is not
# zero is judged against the square of 32 units in the last place of the largest input
# (``gate_numerics.variance_is_degenerate``): that covers input rounding without a
# scale-proportional floor that would erase genuine variation after a common translation.


def _finite_or_none(q: Fraction) -> Optional[float]:
    value = to_float(q)
    return value if math.isfinite(value) else None


def _unestimable_result(
    spec: ObjectiveSpec,
    test_type: str,
    n_inc: int,
    n_cand: int,
    mean_inc: float,
    mean_cand: float,
    exact_delta: Fraction,
) -> ObjectiveResult:
    """Objective result when the standard error is unestimable (total variance == 0).

    When both arms have zero observed variance, the SE is genuinely
    unestimable. Substituting a tiny floor (e.g. 1e-10) would manufacture a
    near-infinite test statistic and a spuriously significant superiority
    verdict from an underpowered/degenerate sample. Per spec §7.3, we instead
    report both p-values as 1.0 so the objective cannot pass non-inferiority or
    superiority and the gate fails closed (never a false Promote).
    """
    return ObjectiveResult(
        name=spec.name,
        test_type=test_type,
        n_incumbent=n_inc,
        n_candidate=n_cand,
        mean_incumbent=mean_inc,
        mean_candidate=mean_cand,
        delta=_finite_or_none(exact_delta),
        std_pooled=0.0,
        t_statistic=None,
        df=None,
        p_value_noninf=1.0,
        p_value_super=1.0,
        epsilon=spec.epsilon,
        verdict="inconclusive",
    )


def _missing_evidence_result(
    spec: ObjectiveSpec, inc_arm: Optional[ArmStats], cand_arm: Optional[ArmStats]
) -> _MissingEvidenceResult:
    """Inconclusive result for an objective with no entry on one arm or on both.

    A missing statistic is never read as 0.0, which could decide the comparison (tvl#262);
    the result carries the code the measurement readiness check uses for the same input.
    """
    mean_inc = None if inc_arm is None else inc_arm.mean
    mean_cand = None if cand_arm is None else cand_arm.mean
    delta = None
    if inc_arm is not None and cand_arm is not None:
        delta = _finite_or_none(cand_arm.exact_mean - inc_arm.exact_mean)
    return _MissingEvidenceResult(
        name=spec.name,
        test_type="welch",
        n_incumbent=0 if inc_arm is None else inc_arm.n,
        n_candidate=0 if cand_arm is None else cand_arm.n,
        mean_incumbent=mean_inc,
        mean_candidate=mean_cand,
        delta=delta,
        std_pooled=None,
        t_statistic=None,
        df=None,
        p_value_noninf=1.0,
        p_value_super=1.0,
        epsilon=spec.epsilon,
        verdict="inconclusive",
    )


def _test_from_samples(
    spec: ObjectiveSpec,
    inc_samples: List[float],
    cand_samples: List[float],
    paired: bool,
) -> ObjectiveResult:
    """Perform t-tests from raw sample data (each arm has at least one value)."""
    n_inc = len(inc_samples)
    n_cand = len(cand_samples)
    if paired and n_inc != n_cand:
        raise _evidence_error([_issue(spec.name, "paired_evidence_invalid", _PAIRED_MESSAGE)])

    exact_inc, var_inc = sample_moments(inc_samples)
    exact_cand, var_cand = sample_moments(cand_samples)
    mean_inc = to_float(exact_inc)
    mean_cand = to_float(exact_cand)

    # Direction: +1 for maximize (higher is better), -1 for minimize (lower is better)
    sigma = 1 if spec.direction == "maximize" else -1

    # A single sample provides no variance estimate, so no t-test is defined.
    # Mirror the aggregated-stats sibling (`_test_from_stats`) and degrade to an
    # 'inconclusive' verdict instead of dividing by (n - 1) == 0 further down
    # (Welch-Satterthwaite df), which raised ZeroDivisionError.
    if n_inc < 2 or n_cand < 2:
        return ObjectiveResult(
            name=spec.name,
            test_type="welch",
            n_incumbent=n_inc,
            n_candidate=n_cand,
            mean_incumbent=mean_inc,
            mean_candidate=mean_cand,
            delta=_finite_or_none(exact_cand - exact_inc),
            std_pooled=None,
            t_statistic=None,
            df=None,
            p_value_noninf=1.0,
            p_value_super=1.0,
            epsilon=spec.epsilon,
            verdict="inconclusive",
        )

    if paired:
        return _paired_samples_test(spec, inc_samples, cand_samples, mean_inc, mean_cand, sigma)

    return _welch_test(
        spec, n_inc, n_cand, (mean_inc, exact_inc, var_inc), (mean_cand, exact_cand, var_cand), sigma
    )


def _clip_p_value(p: float) -> float:
    """Clip to [1e-300, 1]. A NaN is not evidence: it becomes 1.0, so it can never pass a test."""
    if math.isnan(p):
        return 1.0
    return max(1e-300, min(1.0, p))


def _one_sided_t_tests(
    signed_effect: Fraction, epsilon: Any, se_squared: Fraction, df: float
) -> Tuple[float, float, float, float]:
    """Return ``(t_noninf, p_noninf, p_inferior, p_super)`` for a signed effect.

    Non-inferiority: H0: sigma * delta < -epsilon, t = (sigma * delta + epsilon) / se.
    Superiority: H0: sigma * delta <= epsilon, t = (sigma * delta - epsilon) / se.

    The effect, the margin and both numerators are exact numbers (the decimals the inputs are
    written as), so a result exactly on a margin has the numerator 0; ``se_squared`` is exact and
    positive. Only the statistic is converted to a float."""
    margin = exact(epsilon)
    t_noninf = t_statistic(signed_effect + margin, se_squared)
    p_noninf = scipy_stats.t.sf(t_noninf, df)
    p_inferior = scipy_stats.t.cdf(t_noninf, df)

    t_super = t_statistic(signed_effect - margin, se_squared)
    p_super = scipy_stats.t.sf(t_super, df)
    return t_noninf, p_noninf, p_inferior, p_super


def _paired_samples_test(
    spec: ObjectiveSpec,
    inc_samples: List[float],
    cand_samples: List[float],
    mean_inc: float,
    mean_cand: float,
    sigma: int,
) -> ObjectiveResult:
    """Paired t-test over equal-length samples (n > 1)."""
    n_inc = len(inc_samples)
    n_cand = len(cand_samples)
    mean_diff, var_diff = paired_moments(cand_samples, inc_samples)
    input_scale = max(abs(x) for x in [*inc_samples, *cand_samples])
    if variance_is_degenerate(var_diff, input_scale):
        # Zero variance in the paired differences -> SE unestimable.
        # Do not floor to 1e-10 (which would fabricate significance).
        return _unestimable_result(spec, "paired", n_inc, n_cand, mean_inc, mean_cand, mean_diff)
    n = len(cand_samples)
    df = n - 1

    t_noninf, p_noninf, p_inferior, p_super = _one_sided_t_tests(
        sigma * mean_diff, spec.epsilon, var_diff / n, df
    )

    return ObjectiveResult(
        name=spec.name,
        test_type="paired",
        n_incumbent=n_inc,
        n_candidate=n_cand,
        mean_incumbent=mean_inc,
        mean_candidate=mean_cand,
        delta=_finite_or_none(mean_diff),
        std_pooled=sqrt_float(var_diff),
        t_statistic=t_noninf,
        df=df,
        p_value_noninf=_clip_p_value(p_noninf),
        p_value_super=_clip_p_value(p_super),
        p_value_inferior=_clip_p_value(p_inferior),
        epsilon=spec.epsilon,
    )


def _welch_df(var_inc: Fraction, var_cand: Fraction, n_inc: int, n_cand: int) -> float:
    """Welch-Satterthwaite degrees of freedom, from exact variances."""
    if var_inc > 0 or var_cand > 0:
        num = (var_inc / n_inc + var_cand / n_cand) ** 2
        denom = (var_inc / n_inc) ** 2 / (n_inc - 1) + (var_cand / n_cand) ** 2 / (n_cand - 1)
        return to_float(num / denom)
    return float(min(n_inc, n_cand) - 1)


def _welch_test(
    spec: ObjectiveSpec,
    n_inc: int,
    n_cand: int,
    inc: Tuple[float, Fraction, Fraction],
    cand: Tuple[float, Fraction, Fraction],
    sigma: int,
) -> ObjectiveResult:
    """Welch's t-test from the two arms' ``(reported mean, exact mean, exact variance)``; ``n`` is at least 2 on both.

    The one Welch computation, for raw samples and for summary entries."""
    mean_inc, exact_inc, var_inc = inc
    mean_cand, exact_cand, var_cand = cand
    exact_delta = exact_cand - exact_inc
    total = var_inc + var_cand

    if variance_is_degenerate(total, max(abs(to_float(exact_inc)), abs(to_float(exact_cand)))):
        # Total variance zero -> SE unestimable.
        # Do not floor to 1e-10, which would manufacture a near-infinite t-statistic and a
        # false Promote.
        return _unestimable_result(spec, "welch", n_inc, n_cand, mean_inc, mean_cand, exact_delta)

    se_squared = var_inc / n_inc + var_cand / n_cand
    df = _welch_df(var_inc, var_cand, n_inc, n_cand)
    t_noninf, p_noninf, p_inferior, p_super = _one_sided_t_tests(
        sigma * exact_delta, spec.epsilon, se_squared, df
    )

    return ObjectiveResult(
        name=spec.name,
        test_type="welch",
        n_incumbent=n_inc,
        n_candidate=n_cand,
        mean_incumbent=mean_inc,
        mean_candidate=mean_cand,
        delta=_finite_or_none(exact_delta),
        std_pooled=sqrt_float(total / 2),
        t_statistic=t_noninf,
        df=df,
        p_value_noninf=_clip_p_value(p_noninf),
        p_value_super=_clip_p_value(p_super),
        p_value_inferior=_clip_p_value(p_inferior),
        epsilon=spec.epsilon,
    )


def _test_from_stats(spec: ObjectiveSpec, inc: ArmStats, cand: ArmStats) -> ObjectiveResult:
    """Perform t-tests from aggregated statistics (both arms are canonical summary entries)."""
    sigma = 1 if spec.direction == "maximize" else -1
    assert inc.variance is not None and cand.variance is not None  # a summary entry always has a variance
    return _welch_test(
        spec, inc.n, cand.n, (inc.mean, inc.exact_mean, inc.variance), (cand.mean, cand.exact_mean, cand.variance), sigma
    )


def _test_banded_objective(
    spec: ObjectiveSpec,
    cand_data: Optional[Dict[str, Any]],
    alpha: float,
) -> BandedResult:
    """Perform TOST equivalence test for banded objective.

    IMPORTANT: TOST uses (1 - 2α) confidence interval, not (1 - α).
    For α = 0.05, we use 90% CI.

    The candidate's entry is read by ``arm_stats`` (one form, nothing defaulted). Every
    comparison with a band edge is exact: the edges and the mean are read as the decimal
    numbers they are written as, so a mean written ``0.3`` is on the edge of a band written
    ``center: 0.2, tol: 0.1`` and is never inside it by rounding (F-022). The two t numerators
    and the standard error are exact too, and only the statistics are floats.
    """
    band = spec.band or {}
    target = band.get("target")
    band_alpha = band.get("alpha", alpha)

    edges = band_edges(target)
    if edges is None:
        return BandedResult(name=spec.name, verdict="inconclusive")
    exact_lower, exact_upper = edges
    band_lower, band_upper = to_float(exact_lower), to_float(exact_upper)

    arm = arm_stats(cand_data, spec.name)
    if arm is None:
        return BandedResult(name=spec.name, verdict="inconclusive")
    mean, std, n = arm.mean, arm.std, arm.n
    exact_mean = arm.exact_mean
    below = exact_mean < exact_lower
    above = exact_mean > exact_upper
    if n < 2 or arm.variance is None:
        # Formal semantics §9.5: a point estimate outside the declared band is
        # rejected; an on-target result without the evidence TOST needs is
        # inconclusive.
        if below or above:
            return BandedResult(
                name=spec.name,
                n=n,
                mean=mean,
                band_lower=band_lower,
                band_upper=band_upper,
                verdict="out_of_band",
            )
        return BandedResult(name=spec.name, verdict="inconclusive")

    se_squared = arm.variance / n
    se = sqrt_float(se_squared)
    df = n - 1

    # TOST: Two one-sided tests
    # H01: μ <= L, reject at α → t1 = (mean - L) / SE
    # H02: μ >= U, reject at α → t2 = (U - mean) / SE
    # With se = 0 (zero sample variance) each statistic is ±∞ by the sign of
    # its numerator, so a mean strictly inside [L, U] rejects both nulls
    # (Definition 9.6); a mean on a band edge rejects neither (t = 0).
    # The numerators are exact differences, so a tie is a tie.
    t1 = t_statistic(exact_mean - exact_lower, se_squared)
    t2 = t_statistic(exact_upper - exact_mean, se_squared)

    p1 = scipy_stats.t.sf(t1, df)
    p2 = scipy_stats.t.sf(t2, df)

    # (1 - 2α) confidence interval: the upper-tail critical value, never 1 - (1 - α)
    t_crit = scipy_stats.t.isf(band_alpha, df)
    ci_lower = mean - t_crit * se
    ci_upper = mean + t_crit * se

    return BandedResult(
        name=spec.name,
        test_type="tost",
        n=n,
        mean=mean,
        std=std,
        ci_lower=ci_lower,
        ci_upper=ci_upper,
        band_lower=band_lower,
        band_upper=band_upper,
        p_value_lower=_clip_p_value(p1),
        p_value_upper=_clip_p_value(p2),
        verdict=_tost_verdict(p1, p2, band_alpha, below, above, exact_lower < exact_mean < exact_upper),
    )


def _tost_verdict(
    p1: float, p2: float, band_alpha: float, below: bool, above: bool, strictly_inside: bool
) -> str:
    # Pass if max(p1, p2) < alpha, equivalently if the (1 - 2α) CI ⊂ (L, U): a mean on an
    # edge, or outside, never passes, whatever alpha is.
    #
    # NOTE: the in_band p-value test is *exactly* equivalent to "CI ⊂ [L, U]"
    # (t_crit uses 1 - band_alpha, i.e. the 1 - 2α interval), so a CI-based
    # classification of the failing case would make the "inconclusive" branch
    # unreachable and would hard-Reject an under-powered but on-target band.
    # Reserve "out_of_band" for a genuinely out-of-band *point estimate*
    # (mean outside [L, U]); an on-target mean whose CI merely spills past the
    # band edge is low-power evidence -> "inconclusive" -> NoDecision
    # (spec promotion-gate-io.md §5.3 and the §6 "TOST fail (power)" row).
    if strictly_inside and max(p1, p2) < band_alpha:
        return "in_band"
    if below or above:
        return "out_of_band"
    return "inconclusive"


# Above this many trials the tail is not summed in exact arithmetic (the sums grow with the trial count).
EXACT_TAIL_TRIAL_LIMIT = 10_000
# Above the limit, a quantile within this relative distance of the threshold is read as above it.
_TAIL_FLOAT_MARGIN = 1e-9


def _upper_bound_within(violations: int, trials: int, threshold: Any, confidence: Any, ci_upper: float) -> bool:
    """True when the one-sided exact (Clopper-Pearson) upper bound of the violation rate is at most ``threshold``.

    With ``k`` violations in ``n`` trials the bound ``u`` solves ``P(X <= k; n, u) = 1 - confidence``, and that
    probability falls as ``u`` grows, so ``u <= threshold`` exactly when ``P(X <= k; n, threshold) <= 1 - confidence``.
    The two numbers are read as the decimals they are written as and the tail is summed in rational
    arithmetic, so a bound that equals the threshold passes. Beyond ``EXACT_TAIL_TRIAL_LIMIT`` trials, or
    for a threshold or confidence outside the open ranges where the rule is stated, the float quantile is
    used, and for a large count a quantile within a relative 1e-9 of the threshold counts as failing (the
    safe side: a promotion is never granted on a float tie)."""
    try:
        t, c = exact(threshold), exact(confidence)
    except (ValueError, TypeError):
        return ci_upper <= threshold
    if violations == trials:
        return ci_upper <= threshold
    if not (0 <= t <= 1 and 0 < c < 1):
        return ci_upper <= threshold
    if trials > EXACT_TAIL_TRIAL_LIMIT:
        return ci_upper <= threshold * (1 - _TAIL_FLOAT_MARGIN)
    a, b = t.numerator, t.denominator
    rest = b - a
    # term_i = C(n, i) a^i (b - a)^(n - i); the tail is sum(term_i, i <= k) / b^n.
    term = rest**trials
    total = term
    for i in range(violations):
        term = term * (trials - i) * a // ((i + 1) * rest) if rest else 0
        total += term
    return total * c.denominator <= (c.denominator - c.numerator) * b**trials


def _test_chance_constraint(
    name: str,
    outcome: Dict[str, Any],
    threshold: float,
    confidence: float,
) -> ChanceResult:
    """Perform Clopper-Pearson exact binomial test for chance constraint.

    Chance constraints are specified as upper bounds on violation rates.
    We compute a one-sided exact upper confidence bound and pass iff
    ci_upper <= threshold.
    """
    if outcome and chance_outcome_problem(outcome, "candidate"):
        # A count that is not stated is never zero, and a stated one is a count: refuse (RFC 0015 2.4).
        raise _evidence_error([{
            "objective": name, "path": f"chance_outcomes.{name}", "code": "contradictory_counts",
            "message": _COUNT_MESSAGE,
        }])
    trials = outcome.get("trials")
    violations = outcome.get("violations")  # absent only for an empty outcome, which has no trials: zero_trials below

    # Definition 9.8 precondition: n = 0 (or no trial count at all) makes the
    # chance check undefined. That is an error outcome, neither Reject nor NoDecision.
    if trials is None or trials <= 0:
        return ChanceResult(
            name=name,
            violations=0,
            trials=0,
            observed_rate=0.0,
            ci_lower=0.0,
            ci_upper=1.0,
            threshold=threshold,
            confidence=confidence,
            verdict="error",
            reason="zero_trials: chance constraint check is undefined with no trials",
            code="zero_trials",
        )

    observed_rate = violations / trials

    # Clopper-Pearson exact confidence interval. The confidence goes to the quantile function as
    # it is: 1 - (1 - confidence) rounds a small confidence to 0 and turns a failed check into a pass.
    if violations == 0:
        ci_lower = 0.0
    else:
        ci_lower = scipy_stats.beta.isf(confidence, violations, trials - violations + 1)

    if violations == trials:
        ci_upper = 1.0
    else:
        ci_upper = scipy_stats.beta.ppf(confidence, violations + 1, trials - violations)

    # The decision compares the exact binomial tail at the threshold; the quantile above is for reporting.
    passes = _upper_bound_within(violations, trials, threshold, confidence, ci_upper)
    if passes:
        verdict = "pass"
        reason = ""
        # The printed bound never contradicts the verdict: the exact bound is at most the threshold.
        ci_upper = min(ci_upper, float(threshold))
    else:
        verdict = "fail"
        # Likewise a failing bound is printed above the threshold, however close the two are.
        if ci_upper <= threshold:
            ci_upper = math.nextafter(float(threshold), math.inf)
        shown = f"{ci_upper:.4f}"
        if float(shown) <= threshold:
            shown = repr(ci_upper)
        reason = f"ci_upper ({shown}) > threshold ({threshold})"

    return ChanceResult(
        name=name,
        violations=violations,
        trials=trials,
        observed_rate=observed_rate,
        ci_lower=ci_lower,
        ci_upper=ci_upper,
        threshold=threshold,
        confidence=confidence,
        verdict=verdict,
        reason=reason,
    )


def _benjamini_hochberg(p_values: List[float]) -> List[float]:
    """Apply Benjamini-Hochberg FDR adjustment.

    Returns adjusted p-values that can be compared directly against alpha.
    """
    n = len(p_values)
    if n == 0:
        return []

    # Sort p-values with original indices
    indexed = sorted(enumerate(p_values), key=lambda x: x[1])

    # Compute adjusted p-values
    adjusted = [0.0] * n
    adjusted[indexed[-1][0]] = indexed[-1][1]

    for i in range(n - 2, -1, -1):
        orig_idx, p = indexed[i]
        adj = p * n / (i + 1)
        adjusted[orig_idx] = min(adjusted[indexed[i + 1][0]], adj)

    return [min(1.0, p) for p in adjusted]


def _bonferroni_adjust(p_values: List[float]) -> List[float]:
    """Apply Bonferroni adjustment and return adjusted p-values."""
    n = len(p_values)
    if n == 0:
        return []
    return [min(1.0, p * n) for p in p_values]


def _holm_adjust(p_values: List[float]) -> List[float]:
    """Apply Holm step-down adjustment and return adjusted p-values."""
    n = len(p_values)
    if n == 0:
        return []

    indexed = sorted(enumerate(p_values), key=lambda x: x[1])
    sorted_adjusted: List[float] = [0.0] * n
    running_max = 0.0

    for i, (_, p) in enumerate(indexed):
        raw = (n - i) * p
        running_max = max(running_max, raw)
        sorted_adjusted[i] = min(1.0, running_max)

    adjusted = [0.0] * n
    for i, (orig_idx, _) in enumerate(indexed):
        adjusted[orig_idx] = sorted_adjusted[i]

    return adjusted


def _adjust_pvalues(p_values: List[float], method: str) -> List[float]:
    """Apply a supported multiple-testing adjustment and return adjusted p-values."""
    method_upper = method.upper()
    if method_upper == "BH":
        return _benjamini_hochberg(p_values)
    if method_upper == "BONFERRONI":
        return _bonferroni_adjust(p_values)
    if method_upper == "HOLM":
        return _holm_adjust(p_values)
    return p_values


def _make_legacy_decision(evidence: PromotionEvidence) -> Tuple[str, str]:
    """Make the TVL 1.2 promotion decision based on legacy evidence."""
    # Validation errors come first (spec §9.7 Error branch): not Reject, not NoDecision.
    if evidence.chance_error_codes:
        failing = [n for n, r in evidence.chance_constraints.items() if r.verdict == "error"]
        return ("Error", f"zero_trials: no trials for chance constraints: {', '.join(failing)}")

    # Hard acceptability failures take precedence over inconclusive comparisons.
    if not evidence.all_chance_pass:
        failing = [
            name for name, r in evidence.chance_constraints.items()
            if r.verdict == "fail"
        ]
        return ("Reject", f"Chance constraints failed: {', '.join(failing)}")

    # Only a genuinely out-of-band point estimate is a hard Reject. An
    # under-powered / inconclusive band does not Reject; it merely fails to
    # satisfy the Promote requirement (spec §5.3, "TOST fail (power)").
    if evidence.any_band_out_of_band:
        failing = _objective_names(evidence, BandedResult, lambda verdict: verdict == "out_of_band")
        return ("Reject", f"Banded objectives outside declared band: {', '.join(failing)}")

    if not evidence.all_noninferior:
        return _non_inferiority_decision(evidence)

    # Check for promotion (need at least one superior AND all bands proven in-band)
    if evidence.all_bands_pass and evidence.any_superior:
        superior = _objective_names(evidence, ObjectiveResult, lambda verdict: verdict == "superior")
        return ("Promote", f"All non-inferiority tests pass; superior on: {', '.join(superior)}")

    # All pass but no superiority demonstrated, or a band is inconclusive (low power).
    if not evidence.all_bands_pass:
        inconclusive = _objective_names(evidence, BandedResult, lambda verdict: verdict != "in_band")
        return (
            "NoDecision",
            f"Banded objectives inconclusive (insufficient power): {', '.join(inconclusive)}",
        )
    return ("NoDecision", "All objectives non-inferior but no superiority demonstrated")


def _objective_names(evidence: PromotionEvidence, result_type: type, verdict_matches: Any) -> List[str]:
    """Names of per-objective results of ``result_type`` whose verdict matches."""
    return [
        name for name, r in evidence.per_objective.items()
        if isinstance(r, result_type) and verdict_matches(r.verdict)
    ]


def _non_inferiority_decision(evidence: PromotionEvidence) -> Tuple[str, str]:
    """Decision when non-inferiority is not established on every objective."""
    failing = _objective_names(evidence, ObjectiveResult, lambda verdict: verdict == "inferior")
    if failing:
        return (
            "Reject",
            f"Regression beyond the allowed margin demonstrated on: {', '.join(failing)}",
        )
    missing = [
        name for name, r in evidence.per_objective.items()
        if isinstance(r, _MissingEvidenceResult)
    ]
    if missing:
        return (
            "NoDecision",
            f"missing_statistical_evidence: no samples or complete mean/std/n for: {', '.join(missing)}",
        )
    inconclusive = _objective_names(evidence, ObjectiveResult, lambda verdict: verdict == "inconclusive")
    return (
        "NoDecision",
        f"Non-inferiority not established on: {', '.join(inconclusive)}",
    )

def _make_decision(evidence: PromotionEvidence) -> Tuple[str, str]:
    """Make final promotion decision based on evidence, joining promotion monitors when present.

    A monitor marked ``blocks_promotion: false`` (RFC 0013 2.2(3)) stays in the evidence and is left out of the join.
    """
    legacy_dec, legacy_reason = _make_legacy_decision(evidence)
    blocking = {
        name: result for name, result in evidence.promotion_monitors.items()
        if result.get("blocks_promotion", True) is not False
    }
    if legacy_dec == "Error" or not blocking:
        return (legacy_dec, legacy_reason)
    decision = join_promotion_decisions(
        legacy_dec, [result.get("verdict") for result in blocking.values()],
    )
    if decision == legacy_dec:
        return (legacy_dec, legacy_reason)
    if decision == "Reject":
        names = [name for name, result in blocking.items() if result["verdict"] == "BREACHED"]
        return (decision, f"Promotion monitors breached: {', '.join(names)}")
    names = [name for name, result in blocking.items() if result["verdict"] != "MET"]
    return (decision, f"Promotion monitors inconclusive: {', '.join(names)}")
