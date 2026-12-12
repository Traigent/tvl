"""TVL Promotion Gate - Statistical decision logic for configuration promotion.

This module implements ε-Pareto dominance testing with:
- Non-inferiority tests (Welch's or paired t-test)
- Superiority tests
- Multiple-testing adjustment (Holm/Bonferroni/BH) on superiority and inferiority families
- TOST equivalence for banded objectives
- Clopper-Pearson confidence intervals for chance constraints over violation rates
"""
from __future__ import annotations

import decimal
import math
import numbers
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union

from .errors import ParseError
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
    test_type: str  # "welch", "paired", "precomputed"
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
    """Inconclusive standard-objective result whose arm lacks usable statistics (tvl#262).

    ``conflict`` marks an arm whose stated statistics contradict its own samples,
    as opposed to one that lacks them."""
    code: str = "missing_statistical_evidence"
    conflict: bool = False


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
    adjust = policy.get("adjust", "holm")
    chance_constraints = policy.get("chance_constraints", [])

    # Parse objectives
    obj_specs = _parse_objectives(objectives or [], min_effects)

    # Get measurement values
    inc_objectives = incumbent.get("objective_values", {})
    cand_objectives = candidate.get("objective_values", {})
    cand_chance = candidate.get("chance_outcomes", {})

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
            # Banded objective - use TOST
            result = _test_banded_objective(spec, cand_objectives.get(spec.name, {}), alpha)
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
            result = _test_objective(
                spec,
                inc_objectives.get(spec.name, {}),
                cand_objectives.get(spec.name, {}),
            )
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
            if req is not None and isinstance(outcome, dict) and 0 <= int(outcome.get("k", 0)) <= int(outcome.get("n", 0)):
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
        epsilon = min_effects.get(name, 0.0)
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
    inc_data: Dict[str, Any],
    cand_data: Dict[str, Any],
) -> ObjectiveResult:
    """Perform t-tests for a standard objective."""
    # Check for pre-computed p-value
    if "p_value" in cand_data and "delta" in cand_data:
        return _from_precomputed(spec, cand_data)

    # Get samples or aggregated stats
    inc_samples = inc_data.get("samples")
    cand_samples = cand_data.get("samples")
    paired = cand_data.get("paired", False)

    # Both arms with samples: the test runs on the samples, as before this branch.
    if inc_samples and cand_samples:
        return _test_from_samples(spec, inc_samples, cand_samples, paired)

    # Aggregated stats. An arm with samples is tested on the statistics its samples
    # give; a statistic it states is only a consistency cross-check (tvl#262). An
    # empty samples list is no samples. Stated statistics that contradict an arm's
    # own samples do not decide the objective, whichever path the gate was invoked
    # through.
    if _stated_stats_contradict_samples(inc_data) or _stated_stats_contradict_samples(cand_data):
        return _missing_evidence_result(spec, inc_data, cand_data, conflict=True)
    return _test_from_stats(spec, _arm_stats(inc_data), _arm_stats(cand_data))


_ARM_STAT_KEYS = ("mean", "std", "n")


def _stated_value_agrees(stated: Any, value: float) -> bool:
    """True when a stated mean or std agrees with the sample value it is compared to (tvl#262).

    The allowance is half a unit of the last decimal place the stated value is written with,
    read from ``str(stated)`` before any float conversion, so ``0.0012`` has four places and a
    half unit of 5e-5, ``np.float32(0.701)`` has three, and an integer has none (a half unit of
    0.5). The allowance has a relative floor of 1e-9 of the sample value, so float64 values
    written at full precision agree with the gate's own sums; float32 values are compared
    exactly as float32 and may disagree. A non-finite, boolean or unparseable stated value
    never agrees, and neither does one too large for a float."""
    if isinstance(stated, bool) or not isinstance(stated, numbers.Real):
        return False
    try:
        number = float(stated)
    except OverflowError:
        return False
    if not math.isfinite(number):
        return False
    try:
        exponent = decimal.Decimal(str(stated)).as_tuple().exponent
    except (TypeError, ValueError, ArithmeticError):
        return False
    # A finite Decimal has an int exponent. 'F' (Infinity) and 'n'/'N' (NaN) are not.
    if not isinstance(exponent, int):
        return False
    places = max(0, -exponent)
    allowance = max(0.5 * 10 ** (-places), 1e-9 * abs(value))
    # The 1e-9 relative slack absorbs the rounding of the subtraction itself, so an exact
    # half-unit boundary (samples [1.5, 1.6] against 1.5) is accepted.
    return abs(number - value) <= allowance * (1 + 1e-9)


def _stated_stats_contradict_samples(arm: dict[str, Any]) -> bool:
    """True when an arm with samples states an ``n``, ``mean`` or ``std`` that its own
    samples do not produce (tvl#262). ``n`` must equal the sample count. A stated mean
    must agree with the sample mean to the precision it is written with (see
    ``_stated_value_agrees``). A stated std must agree with either the ddof=1 or the ddof=0
    sample std. The std is compared only when the samples determine one (n >= 2)."""
    samples = arm.get("samples")
    if not samples:
        return False
    n = len(samples)
    mean = sum(samples) / n
    if arm.get("n") is not None and arm["n"] != n:
        return True
    if arm.get("mean") is not None and not _stated_value_agrees(arm["mean"], mean):
        return True
    if n >= 2 and arm.get("std") is not None:
        sum_sq = sum((x - mean) ** 2 for x in samples)
        std_ddof1 = math.sqrt(sum_sq / (n - 1))
        std_ddof0 = math.sqrt(sum_sq / n)
        if not (
            _stated_value_agrees(arm["std"], std_ddof1)
            or _stated_value_agrees(arm["std"], std_ddof0)
        ):
            return True
    return False


def _arm_stats(arm: dict[str, Any]) -> dict[str, Any]:
    """``arm`` with its ``mean``/``std``/``n`` set from its ``samples``; an arm without
    samples is returned unchanged.

    The samples are authoritative: any stated mean, std or n on an arm with samples is
    replaced by the value the samples give (n, the mean, and the ddof=1 sample std, 0.0
    for a single sample). A stated value that does not agree with the samples never gets
    here: ``_stated_stats_contradict_samples`` rejects it first. A single sample has no
    sample std; that arm is inconclusive by the n < 2 rule, which never reads the std."""
    samples = arm.get("samples")
    if not samples:
        return arm
    n = len(samples)
    mean = sum(samples) / n
    var = sum((x - mean) ** 2 for x in samples) / (n - 1) if n > 1 else 0.0
    return {**arm, "mean": mean, "std": math.sqrt(var), "n": n}


def _from_precomputed(spec: ObjectiveSpec, cand_data: Dict[str, Any]) -> ObjectiveResult:
    """Create result from pre-computed values."""
    delta = cand_data.get("delta", 0.0)
    p_value = cand_data.get("p_value", 1.0)
    observed = cand_data.get("observed", 0.0)

    return ObjectiveResult(
        name=spec.name,
        test_type="precomputed",
        n_incumbent=0,
        n_candidate=0,
        mean_incumbent=observed - delta,
        mean_candidate=observed,
        delta=delta,
        std_pooled=None,
        t_statistic=None,
        df=None,
        p_value_noninf=p_value,  # Assume this is the non-inferiority p-value
        p_value_super=1.0,  # Cannot determine from aggregated
        epsilon=spec.epsilon,
    )


# Bound numerical zero by the input representation, rather than by an arbitrary
# relative tolerance.  A paired difference can inherit cancellation/input
# rounding on the order of one ULP of either arm.  We allow 32 ULPs: this small
# conservative factor covers both input rounding and the subsequent mean and
# sample-variance arithmetic, while avoiding a scale-proportional floor that
# can erase genuine variation after a common translation.
_VARIANCE_ERROR_BOUND_ULPS = 32


def _variance_is_degenerate(variance: float, input_scale: float) -> bool:
    """True when an observed variance is effectively zero (SE unestimable).

    Both exact-zero variance and floating-point "roundoff zero" must be caught.
    Identical-but-rounded values (e.g. the sample variance of paired differences
    like 0.9 - 0.5 repeated) produce a variance on the order of 1e-33 rather than
    exactly 0.0; a plain ``variance > 0`` guard would miss it and still fabricate
    a near-infinite test statistic.  For paired samples, ``input_scale`` is the
    largest arm value, so the bound is on the rounding/cancellation error in the
    paired differences, not on their mean.  ``math.ulp`` keeps this threshold at
    float64 representation resolution instead of imposing a coarse relative
    variance floor.
    """
    if variance <= 0:
        return True
    error_bound = _VARIANCE_ERROR_BOUND_ULPS * math.ulp(abs(input_scale))
    return variance <= error_bound ** 2


def _unestimable_result(
    spec: ObjectiveSpec,
    test_type: str,
    n_inc: int,
    n_cand: int,
    mean_inc: float,
    mean_cand: float,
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
        delta=mean_cand - mean_inc,
        std_pooled=0.0,
        t_statistic=None,
        df=None,
        p_value_noninf=1.0,
        p_value_super=1.0,
        epsilon=spec.epsilon,
        verdict="inconclusive",
    )


def _incomplete_stats(arm: dict[str, Any]) -> bool:
    """Some of ``mean``/``std``/``n`` is neither stated nor derivable from the arm's
    samples (``_arm_stats`` has already derived what it could). An arm without
    samples that states none of them is incomplete too (spec §7.2)."""
    return any(arm.get(key) is None for key in _ARM_STAT_KEYS)


def _missing_evidence_result(
    spec: ObjectiveSpec, inc_data: dict[str, Any], cand_data: dict[str, Any], conflict: bool = False
) -> _MissingEvidenceResult:
    """Inconclusive result for an arm with neither samples nor complete mean/std/n, or
    (``conflict``) whose stated statistics contradict its samples.

    A missing statistic is never read as 0.0, which could decide the comparison (tvl#262);
    the result carries the code the measurement readiness check uses for the same input.
    """
    n_inc, mean_inc = _reported_n_and_mean(inc_data, conflict)
    n_cand, mean_cand = _reported_n_and_mean(cand_data, conflict)
    return _MissingEvidenceResult(
        name=spec.name,
        test_type="welch",
        n_incumbent=n_inc,
        n_candidate=n_cand,
        mean_incumbent=mean_inc,
        mean_candidate=mean_cand,
        delta=None if mean_inc is None or mean_cand is None else mean_cand - mean_inc,
        std_pooled=None,
        t_statistic=None,
        df=None,
        p_value_noninf=1.0,
        p_value_super=1.0,
        epsilon=spec.epsilon,
        verdict="inconclusive",
        conflict=conflict,
    )


def _reported_n_and_mean(arm: dict[str, Any], conflict: bool) -> tuple[int, Any]:
    """The n and mean an arm reports as missing-evidence evidence. On a conflict, an arm
    with samples reports the values its samples give, not the stated ones that contradict
    them (tvl#262)."""
    samples = arm.get("samples")
    if conflict and samples:
        return len(samples), sum(samples) / len(samples)
    return arm.get("n") or 0, arm.get("mean")


def _test_from_samples(
    spec: ObjectiveSpec,
    inc_samples: List[float],
    cand_samples: List[float],
    paired: bool,
) -> ObjectiveResult:
    """Perform t-tests from raw sample data."""
    n_inc = len(inc_samples)
    n_cand = len(cand_samples)

    mean_inc = sum(inc_samples) / n_inc if n_inc > 0 else 0.0
    mean_cand = sum(cand_samples) / n_cand if n_cand > 0 else 0.0
    delta = mean_cand - mean_inc

    # Direction: +1 for maximize (higher is better), -1 for minimize (lower is better)
    sigma = 1 if spec.direction == "maximize" else -1
    epsilon = spec.epsilon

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
            delta=delta,
            std_pooled=None,
            t_statistic=None,
            df=None,
            p_value_noninf=1.0,
            p_value_super=1.0,
            epsilon=epsilon,
            verdict="inconclusive",
        )

    if paired and n_inc == n_cand and n_inc > 1:
        return _paired_samples_test(spec, inc_samples, cand_samples, mean_inc, mean_cand, sigma)

    return _welch_samples_test(spec, inc_samples, cand_samples, mean_inc, mean_cand, sigma)


def _clip_p_value(p: float) -> float:
    return max(1e-300, min(1.0, p))


def _one_sided_t_tests(
    signed_effect: float, epsilon: float, se: float, df: float
) -> Tuple[float, float, float, float]:
    """Return ``(t_noninf, p_noninf, p_inferior, p_super)`` for a signed effect.

    Non-inferiority: H0: sigma * delta < -epsilon, t = (sigma * delta + epsilon) / se.
    Superiority: H0: sigma * delta <= epsilon, t = (sigma * delta - epsilon) / se.
    """
    t_noninf = (signed_effect + epsilon) / se
    p_noninf = scipy_stats.t.sf(t_noninf, df)
    p_inferior = scipy_stats.t.cdf(t_noninf, df)

    t_super = (signed_effect - epsilon) / se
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
    diffs = [c - i for c, i in zip(cand_samples, inc_samples)]
    mean_diff = sum(diffs) / len(diffs)
    var_diff = sum((d - mean_diff) ** 2 for d in diffs) / (len(diffs) - 1)
    input_scale = max(abs(x) for x in [*inc_samples, *cand_samples])
    if _variance_is_degenerate(var_diff, input_scale):
        # Zero variance in the paired differences -> SE unestimable.
        # Do not floor to 1e-10 (which would fabricate significance).
        return _unestimable_result(
            spec, "paired", n_inc, n_cand, mean_inc, mean_cand
        )
    std_diff = math.sqrt(var_diff)
    se = std_diff / math.sqrt(len(diffs))
    df = len(diffs) - 1

    t_noninf, p_noninf, p_inferior, p_super = _one_sided_t_tests(
        sigma * mean_diff, spec.epsilon, se, df
    )

    return ObjectiveResult(
        name=spec.name,
        test_type="paired",
        n_incumbent=n_inc,
        n_candidate=n_cand,
        mean_incumbent=mean_inc,
        mean_candidate=mean_cand,
        delta=mean_cand - mean_inc,
        std_pooled=std_diff,
        t_statistic=t_noninf,
        df=df,
        p_value_noninf=_clip_p_value(p_noninf),
        p_value_super=_clip_p_value(p_super),
        p_value_inferior=_clip_p_value(p_inferior),
        epsilon=spec.epsilon,
    )


def _welch_df(var_inc: float, var_cand: float, n_inc: int, n_cand: int) -> float:
    """Welch-Satterthwaite degrees of freedom."""
    if var_inc > 0 or var_cand > 0:
        num = (var_inc / n_inc + var_cand / n_cand) ** 2
        denom = (var_inc / n_inc) ** 2 / (n_inc - 1) + (var_cand / n_cand) ** 2 / (n_cand - 1)
        return num / denom if denom > 0 else 1
    return min(n_inc, n_cand) - 1


def _welch_samples_test(
    spec: ObjectiveSpec,
    inc_samples: List[float],
    cand_samples: List[float],
    mean_inc: float,
    mean_cand: float,
    sigma: int,
) -> ObjectiveResult:
    """Welch's t-test (the default) over samples with n > 1 in each arm."""
    n_inc = len(inc_samples)
    n_cand = len(cand_samples)
    delta = mean_cand - mean_inc
    var_inc = sum((x - mean_inc) ** 2 for x in inc_samples) / (n_inc - 1) if n_inc > 1 else 0
    var_cand = sum((x - mean_cand) ** 2 for x in cand_samples) / (n_cand - 1) if n_cand > 1 else 0

    if _variance_is_degenerate(var_inc + var_cand, max(abs(mean_inc), abs(mean_cand))):
        # Total variance zero -> SE unestimable. Do not floor to 1e-10, which
        # would manufacture a near-infinite t-statistic and a false Promote.
        return _unestimable_result(spec, "welch", n_inc, n_cand, mean_inc, mean_cand)

    se = math.sqrt(var_inc / n_inc + var_cand / n_cand)
    df = _welch_df(var_inc, var_cand, n_inc, n_cand)
    t_noninf, p_noninf, p_inferior, p_super = _one_sided_t_tests(
        sigma * delta, spec.epsilon, se, df
    )

    std_pooled = math.sqrt((var_inc + var_cand) / 2) if var_inc + var_cand > 0 else 0

    return ObjectiveResult(
        name=spec.name,
        test_type="welch",
        n_incumbent=n_inc,
        n_candidate=n_cand,
        mean_incumbent=mean_inc,
        mean_candidate=mean_cand,
        delta=delta,
        std_pooled=std_pooled,
        t_statistic=t_noninf,
        df=df,
        p_value_noninf=_clip_p_value(p_noninf),
        p_value_super=_clip_p_value(p_super),
        p_value_inferior=_clip_p_value(p_inferior),
        epsilon=spec.epsilon,
    )


def _test_from_stats(
    spec: ObjectiveSpec,
    inc_data: Dict[str, Any],
    cand_data: Dict[str, Any],
) -> ObjectiveResult:
    """Perform t-tests from aggregated statistics."""
    if _incomplete_stats(inc_data) or _incomplete_stats(cand_data):
        return _missing_evidence_result(spec, inc_data, cand_data)

    # _incomplete_stats above returned False, so every statistic is present and not None.
    mean_inc = inc_data["mean"]
    std_inc = inc_data["std"]
    n_inc = inc_data["n"]

    mean_cand = cand_data["mean"]
    std_cand = cand_data["std"]
    n_cand = cand_data["n"]

    if n_inc < 2 or n_cand < 2:
        return ObjectiveResult(
            name=spec.name,
            test_type="welch",
            n_incumbent=n_inc,
            n_candidate=n_cand,
            mean_incumbent=mean_inc,
            mean_candidate=mean_cand,
            delta=mean_cand - mean_inc,
            std_pooled=None,
            t_statistic=None,
            df=None,
            p_value_noninf=1.0,
            p_value_super=1.0,
            epsilon=spec.epsilon,
            verdict="inconclusive",
        )

    delta = mean_cand - mean_inc
    sigma = 1 if spec.direction == "maximize" else -1
    epsilon = spec.epsilon

    var_inc = std_inc ** 2
    var_cand = std_cand ** 2
    if _variance_is_degenerate(var_inc + var_cand, max(abs(mean_inc), abs(mean_cand))):
        # Both reported stds are zero -> SE unestimable. Do not floor to 1e-10,
        # which would manufacture a false Promote from a degenerate sample.
        return _unestimable_result(spec, "welch", n_inc, n_cand, mean_inc, mean_cand)
    se = math.sqrt(var_inc / n_inc + var_cand / n_cand)

    # Welch-Satterthwaite df
    if var_inc > 0 or var_cand > 0:
        num = (var_inc / n_inc + var_cand / n_cand) ** 2
        denom = (var_inc / n_inc) ** 2 / (n_inc - 1) + (var_cand / n_cand) ** 2 / (n_cand - 1)
        df = num / denom if denom > 0 else 1
    else:
        df = min(n_inc, n_cand) - 1

    t_noninf = (sigma * delta + epsilon) / se
    p_noninf = scipy_stats.t.sf(t_noninf, df)
    p_inferior = scipy_stats.t.cdf(t_noninf, df)

    t_super = (sigma * delta - epsilon) / se
    p_super = scipy_stats.t.sf(t_super, df)

    return ObjectiveResult(
        name=spec.name,
        test_type="welch",
        n_incumbent=n_inc,
        n_candidate=n_cand,
        mean_incumbent=mean_inc,
        mean_candidate=mean_cand,
        delta=delta,
        std_pooled=math.sqrt((var_inc + var_cand) / 2),
        t_statistic=t_noninf,
        df=df,
        p_value_noninf=max(1e-300, min(1.0, p_noninf)),
        p_value_super=max(1e-300, min(1.0, p_super)),
        p_value_inferior=max(1e-300, min(1.0, p_inferior)),
        epsilon=epsilon,
    )


def _test_banded_objective(
    spec: ObjectiveSpec,
    cand_data: Dict[str, Any],
    alpha: float,
) -> BandedResult:
    """Perform TOST equivalence test for banded objective.

    IMPORTANT: TOST uses (1 - 2α) confidence interval, not (1 - α).
    For α = 0.05, we use 90% CI.
    """
    band = spec.band or {}
    target = band.get("target")
    band_alpha = band.get("alpha", alpha)

    bounds = _band_target_bounds(target)
    if bounds is None:
        return BandedResult(name=spec.name, verdict="inconclusive")
    band_lower, band_upper = bounds

    mean, std, n = _band_candidate_stats(cand_data)
    # Fail closed on malformed statistics: NaN/inf mean, non-integer or negative
    # n, or (below) a NaN/negative/infinite std never become evidence.
    if not _is_real(mean) or not math.isfinite(mean) or not _is_count(n):
        return BandedResult(name=spec.name, verdict="inconclusive")
    if n < 2:
        # Formal semantics §9.5: a point estimate outside the declared band is
        # rejected; an on-target result without the evidence TOST needs is
        # inconclusive. With n = 0 there is no point estimate.
        if n >= 1 and (mean < band_lower or mean > band_upper):
            return BandedResult(
                name=spec.name,
                n=n,
                mean=mean,
                band_lower=band_lower,
                band_upper=band_upper,
                verdict="out_of_band",
            )
        return BandedResult(name=spec.name, verdict="inconclusive")

    if not _is_real(std) or not math.isfinite(std) or std < 0:
        return BandedResult(name=spec.name, verdict="inconclusive")

    se = std / math.sqrt(n)
    df = n - 1

    # TOST: Two one-sided tests
    # H01: μ <= L, reject at α → t1 = (mean - L) / SE
    # H02: μ >= U, reject at α → t2 = (U - mean) / SE
    # With se = 0 (zero sample variance) each statistic is ±∞ by the sign of
    # its numerator, so a mean strictly inside [L, U] rejects both nulls
    # (Definition 9.6); a mean on a band edge rejects neither (t = 0).
    t1 = _t_statistic(mean - band_lower, se)
    t2 = _t_statistic(band_upper - mean, se)

    p1 = scipy_stats.t.sf(t1, df)
    p2 = scipy_stats.t.sf(t2, df)

    # (1 - 2α) confidence interval
    t_crit = scipy_stats.t.ppf(1 - band_alpha, df)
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
        verdict=_tost_verdict(p1, p2, band_alpha, mean, band_lower, band_upper),
    )


def _t_statistic(numerator: float, se: float) -> float:
    """``numerator / se``, taking its limit ±∞ (or 0 for a zero numerator) when se = 0."""
    if se > 0:
        return numerator / se
    if se != 0:
        raise ValueError("standard error must be a non-negative number")
    if numerator == 0:
        return 0.0
    return math.copysign(math.inf, numerator)


def _is_real(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _is_count(n: Any) -> bool:
    """A non-negative integer count (integral floats such as 10.0 are accepted)."""
    if not _is_real(n) or not math.isfinite(n):
        return False
    return n >= 0 and n == int(n)


def _band_target_bounds(target: Any) -> Optional[Tuple[Any, Any]]:
    """Band bounds from ``[low, high]`` or ``{center, tol}``; None if neither form."""
    if isinstance(target, list) and len(target) == 2:
        return float(target[0]), float(target[1])
    if isinstance(target, dict):
        center = target.get("center", 0)
        tol = target.get("tol", 0)
        return center - tol, center + tol
    return None


def _band_candidate_stats(cand_data: Dict[str, Any]) -> Tuple[Any, Any, Any]:
    """Candidate ``(mean, std, n)`` from samples (n >= 2) or aggregated stats."""
    samples = cand_data.get("samples")
    if samples is not None and len(samples) >= 2:
        n = len(samples)
        mean = sum(samples) / n
        var = sum((x - mean) ** 2 for x in samples) / (n - 1)
        return mean, math.sqrt(var), n
    if samples is not None and len(samples) == 1 and cand_data.get("mean") is None:
        # A lone sample is the point estimate unless a full aggregated mean/std/n
        # set is supplied; a stray n alone never fabricates mean=0.
        return samples[0], 0.0, 1
    return cand_data.get("mean", 0.0), cand_data.get("std", 0.0), cand_data.get("n", 0)


def _tost_verdict(p1: float, p2: float, band_alpha: float, mean: Any, band_lower: Any, band_upper: Any) -> str:
    # Pass if max(p1, p2) < alpha, equivalently if the (1 - 2α) CI ⊂ [L, U].
    #
    # NOTE: the in_band p-value test is *exactly* equivalent to "CI ⊂ [L, U]"
    # (t_crit uses 1 - band_alpha, i.e. the 1 - 2α interval), so a CI-based
    # classification of the failing case would make the "inconclusive" branch
    # unreachable and would hard-Reject an under-powered but on-target band.
    # Reserve "out_of_band" for a genuinely out-of-band *point estimate*
    # (mean outside [L, U]); an on-target mean whose CI merely spills past the
    # band edge is low-power evidence -> "inconclusive" -> NoDecision
    # (spec promotion-gate-io.md §5.3 and the §6 "TOST fail (power)" row).
    if max(p1, p2) < band_alpha:
        return "in_band"
    if mean < band_lower or mean > band_upper:
        return "out_of_band"
    return "inconclusive"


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
    violations = outcome.get("violations", 0)
    trials = outcome.get("trials")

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

    if violations < 0 or violations > trials:
        return ChanceResult(
            name=name,
            violations=max(0, int(violations)),
            trials=trials,
            observed_rate=0.0,
            ci_lower=0.0,
            ci_upper=1.0,
            threshold=threshold,
            confidence=confidence,
            verdict="fail",
            reason=f"Invalid violation count {violations} for {trials} trials",
        )

    observed_rate = violations / trials

    # Clopper-Pearson exact confidence interval
    alpha_tail = 1 - confidence

    if violations == 0:
        ci_lower = 0.0
    else:
        ci_lower = scipy_stats.beta.ppf(alpha_tail, violations, trials - violations + 1)

    if violations == trials:
        ci_upper = 1.0
    else:
        ci_upper = scipy_stats.beta.ppf(1 - alpha_tail, violations + 1, trials - violations)

    # Pass if the upper bound is at or below the allowed violation rate.
    if ci_upper <= threshold:
        verdict = "pass"
        reason = ""
    else:
        verdict = "fail"
        reason = f"ci_upper ({ci_upper:.4f}) > threshold ({threshold})"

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
        if isinstance(r, _MissingEvidenceResult) and not r.conflict
    ]
    conflicting = [
        name for name, r in evidence.per_objective.items()
        if isinstance(r, _MissingEvidenceResult) and r.conflict
    ]
    if missing or conflicting:
        parts = []
        if missing:
            parts.append(
                f"missing_statistical_evidence: no samples or complete mean/std/n for: {', '.join(missing)}"
            )
        if conflicting:
            parts.append(
                "missing_statistical_evidence: stated statistics disagree with the samples for: "
                f"{', '.join(conflicting)}"
            )
        return ("NoDecision", "; ".join(parts))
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
