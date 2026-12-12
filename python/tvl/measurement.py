from __future__ import annotations

import math
import numbers
from fractions import Fraction
from pathlib import Path
from typing import Any

from .configuration import candidate_validity_issues, module_id_problem
from .gate_numerics import band_edges, exact, to_float
from tvl.errors import ParseError, SchemaError
from .promotion import (
    _CHANCE_KEYS,
    SCIPY_AVAILABLE,
    arm_stats,
    chance_outcome_problem,
    entry_shape_problems,
    evaluate_chance_constraint,
    monitor_outcome_problem,
    pair_evidence_issues,
)
from .schema import measurement_validator
from .versions import check_declared_version
from .yaml_safe import safe_load


def load_measurement(path: Path | str) -> dict[str, Any]:
    p = Path(path)
    try:
        data = safe_load(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise ParseError(str(e))

    if isinstance(data, dict) and data.get("format") == "tvl-runtime-report/1":
        err = SchemaError("unsupported_construct: runtime_report")
        err.code = "unsupported_construct"  # type: ignore[attr-defined]
        err.construct = "runtime_report"  # type: ignore[attr-defined]
        raise err

    check_measurement_schema(data)
    return data


def _path_text(path: Any) -> str:
    return ".".join(str(part) for part in path) or "(bundle)"


def _schema_message(error: Any) -> str:
    """The schema message without the offending value (a bundle value is never echoed)."""
    if error.validator in ("required", "additionalProperties"):
        return str(error.message)
    if error.validator == "type":
        return f"must be of type {error.validator_value}"
    return f"violates {error.validator} {error.validator_value}"


def measurement_schema_issues(data: Any) -> list[dict[str, Any]]:
    """Every way ``data`` is not a well-formed measurement bundle, as ``{path, message}``.

    The JSON schema decides the bundle's shape; each objective entry is read by the one
    entry reader of the gate (``entry_shape_problems``), which also rejects what JSON schema
    cannot (non-finite numbers, numbers beyond the float range, ``n`` as a float)."""
    issues: list[dict[str, Any]] = []
    for error in sorted(measurement_validator().iter_errors(data), key=lambda e: [str(x) for x in e.absolute_path]):
        path = list(error.absolute_path)
        if error.validator == "oneOf" and len(path) == 2 and path[0] == "objective_values":
            continue  # the entry reader below says which form rule is broken
        issues.append({"path": _path_text(path), "message": _schema_message(error)})
    values = data.get("objective_values") if isinstance(data, dict) else None
    if isinstance(values, dict):
        for name, entry in values.items():
            if isinstance(entry, dict):
                for field, message in entry_shape_problems(entry):
                    where = f"objective_values.{name}" + (f".{field}" if field else "")
                    issues.append({"path": where, "message": message})
    return issues


def check_measurement_schema(data: Any) -> None:
    """Raise ``SchemaError`` (with ``issues``) when ``data`` is not a well-formed bundle."""
    issues = measurement_schema_issues(data)
    if issues:
        err = SchemaError(f"{issues[0]['path']}: {issues[0]['message']}")
        err.issues = issues  # type: ignore[attr-defined]
        raise err


def normalize_measurement_bundle(measurement: dict[str, Any]) -> dict[str, Any]:
    """The parts of a well-formed bundle the gate reads; raises ``SchemaError`` otherwise."""
    check_measurement_schema(measurement)
    normalized: dict[str, Any] = {}
    for key in ("bundle_id", "config_id", "module_id", "evaluation"):
        if key in measurement:
            normalized[key] = measurement[key]

    normalized["objective_values"] = measurement.get("objective_values") or {}
    normalized["chance_outcomes"] = measurement.get("chance_outcomes") or {}

    if "monitor_outcomes" in measurement:
        # Copied as stated (the schema has fixed their shape): no count is ever defaulted to zero.
        normalized["monitor_outcomes"] = {
            name: dict(outcome) for name, outcome in measurement["monitor_outcomes"].items() if isinstance(outcome, dict)
        }

    return normalized


def prepare_measurement_bundle(
    module: dict[str, Any],
    measurement: dict[str, Any],
    *,
    role: str = "candidate",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """``(normalized bundle, readiness issues)`` of one bundle; raises ``SchemaError`` when it is malformed."""
    check_declared_version(module)
    normalized = normalize_measurement_bundle(measurement)
    readiness_issues = _evaluate_promotion_readiness(module, normalized, role=role)
    return normalized, readiness_issues


def pair_readiness_issues(
    module: dict[str, Any], incumbent: dict[str, Any], candidate: dict[str, Any]
) -> list[dict[str, Any]]:
    """Readiness issues that need both bundles: ``mixed_evidence_form`` and ``paired_evidence_invalid``.

    An objective that lacks an entry in either bundle is reported by the per-bundle check
    (``missing_statistical_evidence``) and skipped here."""
    inc_values = incumbent.get("objective_values") or {}
    cand_values = candidate.get("objective_values") or {}
    issues: list[dict[str, Any]] = []
    for objective in module.get("objectives") or []:
        name = objective.get("name") if isinstance(objective, dict) else None
        if (
            name
            and isinstance(inc_values.get(name), dict)
            and isinstance(cand_values.get(name), dict)
        ):
            issues.extend(pair_evidence_issues(name, inc_values[name], cand_values[name]))
    return issues


def evidence_identity_issues(module: dict[str, Any], bundle: dict[str, Any], role: str) -> list[dict[str, Any]]:
    """RFC 0015 2.3: the ``evaluation`` block of ``bundle`` against what the module pins.

    The evaluation set is ``evaluation_set.holdout`` when the module declares one, else
    ``evaluation_set``. ``dataset`` and ``snapshot_id`` are always compared; ``seed`` and
    ``digest`` when that set declares them. A key that is missing, or differs, is the issue
    ``evidence_mismatch`` at ``<role>.evaluation.<key>``. The block is the producer's
    declaration, not proof: the check catches a bundle from another dataset, snapshot or
    module, not a producer who declares the right values. Messages never repeat a value."""
    evaluation_set = module.get("evaluation_set") or {}
    pinned = evaluation_set.get("holdout") or evaluation_set
    expected = {
        "dataset": pinned.get("dataset"),
        "seed": pinned.get("seed"),
        "digest": pinned.get("digest"),
        "snapshot_id": (module.get("environment") or {}).get("snapshot_id"),
    }
    declared = bundle.get("evaluation") or {}
    issues: list[dict[str, Any]] = _module_id_issues(module, bundle, role)
    for key, want in expected.items():
        if want is None and key in ("seed", "digest"):
            continue
        path = f"{role}.evaluation.{key}"
        if key not in declared:
            issues.append(
                {"code": "evidence_mismatch", "path": path, "message": f"The bundle does not declare {key}."}
            )
        elif want is None or type(declared[key]) is not type(want) or declared[key] != want:
            issues.append(
                {
                    "code": "evidence_mismatch",
                    "path": path,
                    "message": f"The declared {key} differs from the one the module pins.",
                }
            )
    return issues


def validate_measurement(
    module: dict[str, Any],
    config: dict[str, Any],
    measurement: dict[str, Any],
) -> dict[str, Any]:
    """Validate a candidate configuration and its measurement bundle against a module.

    ``structural`` is the domain and constraint report of the configuration. ``candidate_issues``
    are the issues of ``candidate_validity_issues``: the same configuration and digest checks the
    gate runs before any statistic."""
    from .configuration import validate_configuration

    check_declared_version(module)
    config_report = validate_configuration(module, config)
    normalized, readiness_issues = prepare_measurement_bundle(module, measurement, role="candidate")
    # The same evidence-identity check as the gate's step 3: a bundle measured on another dataset,
    # snapshot or module is not ready (an issue already reported by the readiness check is not repeated).
    known = {(issue.get("code"), issue.get("path")) for issue in readiness_issues}
    readiness_issues = readiness_issues + [
        issue for issue in evidence_identity_issues(module, normalized, "candidate")
        if (issue.get("code"), issue.get("path")) not in known
    ]
    candidate_issues = candidate_validity_issues(module, config, normalized)

    objectives_report = _evaluate_objectives(module, normalized)
    chance_report = _evaluate_chance(module, normalized)
    promotion_monitors = [
        m for m in (module.get("monitors") or [])
        if isinstance(m, dict) and m.get("phase") == "promotion"
    ]

    ok = not candidate_issues and not objectives_report and not chance_report

    result: dict[str, Any] = {
        "ok": ok,
        "promotion_ready": not readiness_issues,
        "promotion_readiness": readiness_issues,
        "candidate_issues": candidate_issues,
        "structural": config_report,
        "operational": objectives_report,
        "chance": chance_report,
    }
    if promotion_monitors:
        from .promotion_monitor import evaluate_promotion_monitor

        reqs_by_name = {
            r["name"]: r for r in (module.get("requirements") or [])
            if isinstance(r, dict) and isinstance(r.get("name"), str)
        }
        mon_outcomes = normalized.get("monitor_outcomes") or {}
        monitors_report: dict[str, Any] = {}
        for mon in promotion_monitors:
            m_name = mon.get("name")
            req = reqs_by_name.get(mon.get("requirement", ""))
            if isinstance(m_name, str) and req is not None and m_name in mon_outcomes:
                outcome = mon_outcomes[m_name]
                if monitor_outcome_problem(req.get("kind"), outcome) is None:
                    monitors_report[m_name] = evaluate_promotion_monitor(req, mon, outcome)
        result["monitors"] = monitors_report
    return result


def _evaluate_objectives(module: dict[str, Any], measurement: dict[str, Any]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    objective_entries = module.get("objectives") or []
    objectives = {
        obj.get("name"): obj for obj in objective_entries
        if isinstance(obj, dict) and obj.get("name")
    }
    canonical = measurement.get("objective_values", {}) or {}

    for name, spec in objectives.items():
        issues.extend(_objective_issues(name, spec, canonical.get(name)))

    return issues


def _objective_issue(name: Any, code: str, message: str) -> dict[str, Any]:
    return {"objective": name, "code": code, "message": message}


def _objective_issues(
    name: Any,
    spec: dict[str, Any],
    data: Any,
) -> list[dict[str, Any]]:
    arm = arm_stats(data, name) if data is not None else None
    if arm is None:
        return [_objective_issue(name, "missing_measurement", "Measurement missing")]
    observed = arm.exact_mean

    band = spec.get("band")
    slo = spec.get("slo")
    direction = (spec.get("direction") or "maximize").lower()

    issues: list[dict[str, Any]] = []
    if band is not None:
        issues.extend(_band_issues(name, band, observed))
    if slo is not None:
        issues.extend(_slo_issues(name, slo, direction, observed))
    return issues


def _band_bounds(band: dict[str, Any]) -> tuple[Any, Any]:
    """The band's edges: exact numbers (the gate's ``band_edges``) when they are finite numbers, else as stated."""
    target = band.get("target")
    if isinstance(target, list) and len(target) == 2:
        low, high = target[0], target[1]
        if _is_finite_number(low) and _is_finite_number(high):
            return exact(low), exact(high)
        return low, high
    if isinstance(target, dict):
        center = target.get("center")
        tol = target.get("tol")
        if center is not None and tol is not None:
            if _is_finite_number(center) and _is_finite_number(tol):
                return band_edges(target)
            return center - tol, center + tol
    return None, None


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, bool) and math.isfinite(value)


def _is_nan(value: Any) -> bool:
    # math.isnan reads numpy scalars and Decimal NaN, which are not float subclasses, so
    # do not replace it with an isinstance(float) check. A value it cannot read as a
    # number (a string, a mapping, an integer beyond the float range) is not NaN.
    try:
        return math.isnan(value)
    except (TypeError, OverflowError):
        return False


def _side(observed: Fraction, bound: Any) -> int:
    """The sign of ``observed - bound``, exact for a finite bound; an infinite bound is on one side of everything."""
    if isinstance(bound, Fraction):
        difference = observed - bound
        return (difference > 0) - (difference < 0)
    if isinstance(bound, bool) or not isinstance(bound, numbers.Real):
        raise TypeError("a band edge or threshold must be a number")
    if math.isinf(bound):
        return -1 if bound > 0 else 1
    return _side(observed, exact(bound))


def _band_issues(name: Any, band: dict[str, Any], observed: Fraction) -> list[dict[str, Any]]:
    low, high = _band_bounds(band)
    # Issue #252: every comparison with a NaN bound is false, so a NaN bound (tested by
    # _is_nan) is a violation too. The comparisons themselves are exact: an edge is a decimal
    # number and the mean is the decimal mean (the gate's arithmetic), never a rounded float.
    if (low is not None and (_is_nan(low) or _side(observed, low) < 0)) or (
        high is not None and (_is_nan(high) or _side(observed, high) > 0)
    ):
        shown = [to_float(x) if isinstance(x, Fraction) else x for x in (low, high)]
        return [_objective_issue(name, "band_violation", f"Value {to_float(observed)} outside band [{shown[0]}, {shown[1]}]")]
    return []


def _slo_issues(name: Any, slo: dict[str, Any], direction: str, observed: Fraction) -> list[dict[str, Any]]:
    threshold = slo.get("threshold")
    if threshold is None:
        return []
    issues: list[dict[str, Any]] = []
    side = None if _is_nan(threshold) else _side(observed, threshold)
    shown = to_float(observed)
    if direction == "minimize" and side is not None and side > 0:
        issues.append(_objective_issue(name, "slo_violation", f"{shown} > threshold {threshold}"))
    if direction == "maximize" and side is not None and side < 0:
        issues.append(_objective_issue(name, "slo_violation", f"{shown} < threshold {threshold}"))
    return issues


def _evaluate_chance(module: dict[str, Any], measurement: dict[str, Any]) -> list[dict[str, Any]]:
    chance_policy = _named_chance_constraints(module)
    chance_outcomes = measurement.get("chance_outcomes", {}) or {}

    if chance_policy and not SCIPY_AVAILABLE:
        return [
            {
                "code": "missing_statistical_runtime",
                "message": (
                    "scipy is required to evaluate chance constraints from violation counts. "
                    "Install the runtime dependencies before using this command."
                ),
            }
        ]

    issues: list[dict[str, Any]] = []
    for constraint in chance_policy:
        issue = _chance_issue(constraint, chance_outcomes)
        if issue is not None:
            issues.append(issue)
    return issues


def _named_chance_constraints(module: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item for item in (module.get("promotion_policy", {}) or {}).get("chance_constraints", []) or []
        if isinstance(item, dict) and item.get("name")
    ]


def _chance_issue(constraint: dict[str, Any], chance_outcomes: dict[str, Any]) -> dict[str, Any] | None:
    name = constraint.get("name")
    if not name:
        return None
    data = chance_outcomes.get(name)
    if data is None:
        return {
            "constraint": name,
            "code": "missing_measurement",
            "message": "Chance outcome missing",
        }

    result = evaluate_chance_constraint(
        name=name,
        outcome=data,
        threshold=constraint.get("threshold", 0.0),
        confidence=constraint.get("confidence", 0.95),
    )
    if result.verdict == "error":
        return {
            "constraint": name,
            "code": result.code or "chance_error",
            "message": result.reason or "Chance constraint check is undefined",
        }
    if result.verdict != "pass":
        return {
            "constraint": name,
            "code": "chance_violation",
            "message": result.reason or "Chance constraint failed",
        }
    return None


def _evaluate_promotion_readiness(
    module: dict[str, Any],
    measurement: dict[str, Any],
    *,
    role: str = "candidate",
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    issues.extend(_calibration_issues(module))
    issues.extend(_module_id_issues(module, measurement, role))
    objective_values = measurement.get("objective_values", {}) or {}
    chance_outcomes = measurement.get("chance_outcomes", {}) or {}
    issues.extend(_unknown_name_issues(module, measurement))
    issues.extend(_objective_evidence_issues(module, objective_values))
    issues.extend(_chance_count_issues(module, chance_outcomes, role=role))
    issues.extend(_monitor_count_issues(module, measurement, role=role))
    issues.extend(_realization_count_issues(module, measurement, role=role))
    return issues


def _calibration_issues(module: dict[str, Any]) -> list[dict[str, Any]]:
    """Refuse promotion under every strict-mode trigger (fail closed).

    The tools cannot validate calibration certificates, so any module that is
    in the strict evidence mode of RFC 0001 section 3.6 (and RFC 0002 section 5
    for composites) is refused. Triggers, with the RFC clause they implement:

    * ``require_calibration_enabled``: promotion_policy.require_calibration.enabled
    * ``chance_constraints``: promotion_policy.chance_constraints is non-empty
      AND the module has something to certify (a cvar or a calibrated
      composite member); with nothing to certify, CalibrationPass holds
      vacuously and the chapter 6 style module still gets a decision
    * ``cvar_governance``: a cvar has governance.require_calibration
    * ``certificate_backed_cvar``: a cvar is declared; every cvar carries a
      calibration block, so its certificate has a TargetProperty. The RFC
      limits this to cvars the candidate consumes; v1 treats every declared
      cvar as consumed, which can only over-refuse.
    * ``composite_calibrated_member``: a composite has a calibrated member
      (gate threshold, signal_accept stop, accept threshold, cvar cardinality,
      or a judge/arm that references a composite with one).

    The guaranteed-selection trigger belongs to the operational profile, which
    the gate does not receive; it has no module field to inspect.
    """
    if not _strict_calibration_triggers(module):
        return []
    return [
        {
            "code": "calibration_evidence_unsupported",
            "message": (
                "This module requires calibration certificates, but the current "
                "measurement bundle and tvl-ci-gate contract cannot validate them."
            ),
        }
    ]


def _strict_calibration_triggers(module: dict[str, Any]) -> list[str]:
    triggers: list[str] = []
    policy = module.get("promotion_policy") or {}
    strict_policy = policy.get("require_calibration") or {}
    if bool(strict_policy.get("enabled")):
        triggers.append("require_calibration_enabled")
    has_chance = bool(policy.get("chance_constraints"))
    cvars = [cvar for cvar in (module.get("cvars") or []) if isinstance(cvar, dict)]
    if any(bool((cvar.get("governance") or {}).get("require_calibration")) for cvar in cvars):
        triggers.append("cvar_governance")
    if cvars:
        triggers.append("certificate_backed_cvar")
    has_composite_member = _has_calibrated_composite_member(module)
    if has_chance and (cvars or has_composite_member):
        triggers.append("chance_constraints")
    if has_composite_member:
        triggers.append("composite_calibrated_member")
    return triggers


def _has_calibrated_composite_member(module: dict[str, Any]) -> bool:
    """RFC 0002 section 3.6 ``Cal``: does any declared composite have a calibrated member?

    Only grammar-defined composite fields are read (arms, gates, aggregate,
    body, stop, cardinality); operational metadata such as ``parameters`` is
    skipped. A judge or nested arm counts only through the calibrated members of
    the composite it references (``Cal(stage) = {}``).
    """
    declared = {
        decl["name"]: decl
        for decl in (module.get("composites") or [])
        if isinstance(decl, dict) and isinstance(decl.get("name"), str)
    }
    cvar_names = {
        cvar["name"]
        for cvar in (module.get("cvars") or [])
        if isinstance(cvar, dict) and isinstance(cvar.get("name"), str)
    }

    def arm_calibrated(arm: Any, seen: frozenset[str]) -> bool:
        if not isinstance(arm, dict):
            return False
        ref = arm.get("composite")
        return isinstance(ref, str) and ref in declared and decl_calibrated(ref, seen)

    def decl_calibrated(name: str, seen: frozenset[str]) -> bool:
        if name in seen:
            return False
        seen = seen | {name}
        decl = declared[name]
        arms = decl.get("arms")
        if isinstance(arms, list) and any(arm_calibrated(arm, seen) for arm in arms):
            return True
        if arm_calibrated(decl.get("body"), seen):
            return True
        gates = decl.get("gates")
        if isinstance(gates, list) and any(isinstance(gate, dict) for gate in gates):
            return True
        stop = decl.get("stop")
        if isinstance(stop, dict) and stop.get("kind") == "signal_accept":
            return True
        aggregate = decl.get("aggregate")
        if isinstance(aggregate, dict):
            if arm_calibrated(aggregate.get("judge"), seen):
                return True
            if isinstance(aggregate.get("accept"), dict) and aggregate["accept"].get("threshold"):
                return True
        return decl.get("cardinality") in cvar_names

    return any(decl_calibrated(name, frozenset()) for name in declared)


def _module_id_issues(module: dict[str, Any], bundle: dict[str, Any], role: str) -> list[dict[str, Any]]:
    """RFC 0015 2.2: a bundle names the module it was measured for, and it is the gate's module."""
    problem = module_id_problem(module, bundle.get("module_id"))
    if problem is None:
        return []
    message = "The bundle does not declare module_id." if problem == "missing" else "The declared module_id differs from the module."
    return [{"code": "evidence_mismatch", "path": f"{role}.module_id", "message": message}]


def _unknown_name_issues(module: dict[str, Any], measurement: dict[str, Any]) -> list[dict[str, Any]]:
    """``unknown_evidence_name``: an objective, chance constraint or promotion monitor the module does not declare."""
    declared = {
        "objective_values": {o.get("name") for o in module.get("objectives") or [] if isinstance(o, dict)},
        "chance_outcomes": {
            c.get("name") for c in (module.get("promotion_policy") or {}).get("chance_constraints") or []
            if isinstance(c, dict)
        },
        "monitor_outcomes": {
            m.get("name") for m in module.get("monitors") or []
            if isinstance(m, dict) and m.get("phase") == "promotion"
        },
    }
    issues: list[dict[str, Any]] = []
    for section, names in declared.items():
        for name in measurement.get(section) or {}:
            if name not in names:
                issues.append(
                    {
                        "path": f"{section}.{name}",
                        "code": "unknown_evidence_name",
                        "message": "The module does not declare this name.",
                    }
                )
    return issues


def _objective_evidence_issues(module: dict[str, Any], objective_values: dict[str, Any]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for objective in module.get("objectives") or []:
        if not isinstance(objective, dict):
            continue
        name = objective.get("name")
        if not name:
            continue
        if objective_values.get(name) is None:
            issues.append(
                {
                    "objective": name,
                    "code": "missing_statistical_evidence",
                    "message": (
                        f"Promotion gate requires objective_values.{name} to provide "
                        "samples or mean/std/n (exactly one form)."
                    ),
                }
            )
    return issues


def _chance_count_issues(
    module: dict[str, Any],
    chance_outcomes: dict[str, Any],
    *,
    role: str = "candidate",
) -> list[dict[str, Any]]:
    """Counts of the chance constraints: the duty to supply them is the candidate's (RFC 0015 2.4).

    An absent incumbent outcome is accepted; any supplied outcome, in either bundle, is validated by
    ``chance_outcome_problem`` (the shape of the library gate)."""
    issues: list[dict[str, Any]] = []
    for constraint in (module.get("promotion_policy", {}) or {}).get("chance_constraints", []) or []:
        if not isinstance(constraint, dict):
            continue
        name = constraint.get("name")
        if not name:
            continue
        data = chance_outcomes.get(name)
        if data is None:
            if role == "candidate":
                issues.append(_missing_chance_counts(name))
            continue
        partial = isinstance(data, dict) and bool(data) and set(data) <= _CHANCE_KEYS and not _CHANCE_KEYS <= set(data)
        if partial:
            issues.append(_missing_chance_counts(name))
        elif chance_outcome_problem(data, role):
            issues.append(
                {
                    "constraint": name,
                    "path": f"chance_outcomes.{name}",
                    "code": "contradictory_counts",
                    "message": chance_outcome_problem(data, role),
                }
            )

    return issues


def _missing_chance_counts(name: Any) -> dict[str, Any]:
    return {
        "constraint": name,
        "code": "missing_chance_counts",
        "message": f"Promotion gate requires chance_outcomes.{name} to provide 'violations' and 'trials'.",
    }


def _monitor_count_issues(
    module: dict[str, Any],
    measurement: dict[str, Any],
    *,
    role: str,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    monitor_outcomes = measurement.get("monitor_outcomes") or {}
    kinds = _requirement_kinds(module)
    for mon in module.get("monitors") or []:
        if not isinstance(mon, dict) or mon.get("phase") != "promotion":
            continue
        m_name = mon.get("name")
        if not isinstance(m_name, str):
            continue
        m_data = monitor_outcomes.get(m_name)
        # The duty to supply the outcome is the candidate's; a supplied outcome is validated in both bundles.
        if m_data is None and role != "candidate":
            continue
        problem = monitor_outcome_problem(kinds.get(mon.get("requirement")), {} if m_data is None else m_data)
        if m_data is None or problem:
            issues.append(
                {
                    "monitor": m_name,
                    "path": f"monitor_outcomes.{m_name}",
                    "code": "missing_monitor_counts",
                    "message": f"Promotion gate requires monitor_outcomes.{m_name}: {problem}",
                }
            )

    return issues


def _requirement_kinds(module: dict[str, Any]) -> dict[Any, Any]:
    return {
        r.get("name"): r.get("kind")
        for r in (module.get("requirements") or [])
        if isinstance(r, dict)
    }


def _realization_count_issues(
    module: dict[str, Any],
    measurement: dict[str, Any],
    *,
    role: str,
) -> list[dict[str, Any]]:
    """RFC 0013 2.7 bundle binding: ``n`` of a promotion monitor against the Realization's Holdout count.

    Only a realized requirement of a module in ``REALIZATION_VERSIONS`` is bound. Without ``among``, ``n`` must equal the
    count; with ``among`` the filter can only remove examples, so ``n`` is at most the count. A
    metered (aggregate_bound) requirement has no count and no binding. A monitor with no usable
    ``n`` is reported by ``missing_monitor_counts`` instead.
    """
    from .realizations import REALIZATION_VERSIONS, realized_holdout_counts

    if role != "candidate" or module.get("tvl_version") not in REALIZATION_VERSIONS:
        return []

    counts = realized_holdout_counts(module)
    if not counts:
        return []
    by_req = {r.get("name"): r for r in (module.get("requirements") or []) if isinstance(r, dict)}
    monitor_outcomes = measurement.get("monitor_outcomes") or {}
    issues: list[dict[str, Any]] = []
    for mon in module.get("monitors") or []:
        if not isinstance(mon, dict) or mon.get("phase") != "promotion":
            continue
        m_name, req_name = mon.get("name"), mon.get("requirement")
        if not isinstance(m_name, str) or req_name not in counts:
            continue
        m_data = monitor_outcomes.get(m_name)
        n = m_data.get("n") if isinstance(m_data, dict) else None
        if type(n) is not int:
            continue
        expected = counts[req_name]
        has_among = "among" in (by_req.get(req_name) or {})
        if (n > expected) if has_among else (n != expected):
            relation = "at most" if has_among else "equal to"
            issues.append(
                {
                    "monitor": m_name,
                    "requirement": req_name,
                    "code": "realization_count_mismatch",
                    "message": (
                        f"Promotion gate requires candidate monitor_outcomes.{m_name}.n to be "
                        f"{relation} the Holdout count of the Realization ({expected})."
                    ),
                }
            )
    return issues
