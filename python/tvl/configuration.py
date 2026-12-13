from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Optional

from .canonical import canonical_json_digest
from .constraints import compile_constraints, evaluate_assignment
from .errors import ParseError, SchemaError
from .model import DuplicateAssignmentError, ExactLiteralLimitError, InvalidDomainError, flatten_assignments
from .operational import check_derived_preconditions
from .schema import configuration_validator
from .versions import check_declared_version
from .yaml_safe import is_inexact_float, safe_load


def load_configuration(path: Path | str) -> dict[str, Any]:
    p = Path(path)
    try:
        data = safe_load(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise ParseError(str(e))

    validator = configuration_validator()
    errors = sorted(validator.iter_errors(data), key=lambda e: [str(part) for part in e.absolute_path])
    if errors:
        err = SchemaError(f"{_path_text(errors[0].absolute_path)}: {errors[0].message}")
        err.issues = [  # type: ignore[attr-defined]
            {"path": _path_text(e.absolute_path), "message": e.message} for e in errors
        ]
        raise err
    shape = assignment_issues(data.get("assignments"))
    if shape:
        err = SchemaError(f"assignments.{shape[0]['path']}: {shape[0]['message']}")
        err.code = shape[0]["code"]  # type: ignore[attr-defined]
        err.issues = [  # type: ignore[attr-defined]
            {"path": f"assignments.{issue['path']}", "code": issue["code"], "message": issue["message"]}
            for issue in shape
        ]
        raise err
    return data


def _path_text(path: Any) -> str:
    return ".".join(str(part) for part in path) or "(configuration)"


def _compiled(module: dict[str, Any]) -> Any:
    try:
        return compile_constraints(module)
    except (InvalidDomainError, ExactLiteralLimitError) as exc:
        # A module whose domains cannot be read has no configuration to check against.
        error = SchemaError(f"invalid domain: {exc}")
        error.code = getattr(exc, "code", "invalid_structural_expression")  # type: ignore[attr-defined]
        raise error from exc


def validate_configuration(module: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    check_declared_version(module)
    return _validate(_compiled(module), module, config)


def assignment_issues(assignments: Any) -> list[dict[str, Any]]:
    """Why ``assignments`` cannot be one unambiguous setting, as ``{code, path, message}``; empty when it can.

    * ``duplicate_assignment_path``: two entries flatten to one variable path (``a.b: 1`` beside
      ``a: {b: 2}``). Which value counts would depend on the order of the keys, so the mapping is
      refused wherever it is read.
    * ``assignment_number_inexact``: a number whose exact decimal text is not the value its
      canonical JSON form gives (more digits than a binary64 holds, or not finite). Two different
      settings would write the same JSON and share one configuration digest, so it is refused.
      Ordinary numbers (``0.1``, ``1e-3``, ``1.50``) denote the value their JSON form gives and are
      accepted.

    Messages name the variable path and never repeat a value."""
    issues: list[dict[str, Any]] = []
    try:
        flatten_assignments(assignments)
    except DuplicateAssignmentError as exc:
        issues.append(
            {
                "code": exc.code,
                "path": exc.path,
                "message": "Two assignments give the same variable path; give each variable once.",
            }
        )
    _inexact_numbers(assignments, "", issues)
    return issues


def _inexact_numbers(node: Any, path: str, issues: list[dict[str, Any]]) -> None:
    if isinstance(node, dict):
        for key, child in node.items():
            _inexact_numbers(child, f"{path}.{key}" if path else str(key), issues)
    elif isinstance(node, list):
        for index, child in enumerate(node):
            _inexact_numbers(child, f"{path}.{index}" if path else str(index), issues)
    elif isinstance(node, float) and (is_inexact_float(node) or not math.isfinite(node)):
        issues.append(
            {
                "code": "assignment_number_inexact",
                "path": path,
                "message": "The number has more digits than the digest can represent; write the shortest form, as a JSON writer prints it.",
            }
        )


def module_id_problem(module: dict[str, Any], declared: Any) -> Optional[str]:
    """Why ``declared`` is not the module's ``module_id`` (None when it is), for a configuration or a bundle:
    ``"missing"`` or ``"differs"``.

    One comparison, direct: the declared value is the module's ``tvl.module`` and of the same type. An
    empty or blank text, a non-text value, another module's id and an absent id are all refused; nothing
    is trimmed, case-folded or defaulted. A document that declares no id is always refused."""
    if declared is None:
        return "missing"
    expected = (module.get("tvl") or {}).get("module")
    if type(declared) is type(expected) and declared == expected:
        return None
    return "differs"


def _validate(compiled: Any, module: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    assignments = config.get("assignments", {}) or {}
    shape_issues = assignment_issues(assignments)
    if any(issue["code"] == "duplicate_assignment_path" for issue in shape_issues):
        # No single setting is given, so nothing is evaluated against the module.
        return {"ok": False, "domains": shape_issues, "constraints": []}
    flat_assignments = flatten_assignments(assignments)

    # Every configuration names its module, for the checker as for the gate.
    problem = module_id_problem(module, config.get("module_id"))
    module_mismatch: list[dict[str, Any]] = []
    if problem is not None:
        module_mismatch.append({
            "code": "module_mismatch",
            "path": "module_id",
            "message": (
                "The configuration does not declare module_id."
                if problem == "missing"
                else "The configuration declares a module_id that differs from the module."
            ),
        })

    unknown = [
        {
            "code": "unknown_assignment",
            "path": path,
            "message": f"Assignment provided for unknown TVAR '{path}'",
        }
        for path in flat_assignments.keys()
        if path not in compiled.domains
    ]

    evaluation = evaluate_assignment(compiled, assignments)
    domain_issues = evaluation["domains"] + unknown + module_mismatch + shape_issues
    # Surface unparseable constraints (unsupported/illegal construct) so validation
    # fails closed instead of silently ignoring the dropped constraint (#49/#51).
    constraint_issues = evaluation["constraints"] + compiled.parse_issues

    ok = not domain_issues and not constraint_issues
    return {
        "ok": ok,
        "domains": domain_issues,
        "constraints": constraint_issues,
    }


def config_digest(config: dict[str, Any]) -> str | None:
    """The configuration digest of RFC 0015 2.2: the lowercase hexadecimal SHA-256 of the canonical
    JSON of the ``assignments`` mapping, as parsed, with no coercion (``1`` and ``1.0`` differ).

    ``config_id``, ``module_id`` and ``metadata`` are not part of it. None when the assignments
    cannot be written as JSON."""
    if any(issue["code"] == "assignment_number_inexact" for issue in assignment_issues(config.get("assignments", {}))):
        return None
    try:
        return canonical_json_digest(config.get("assignments", {}))
    except (TypeError, ValueError):
        return None


_DOMAIN_MESSAGES = {
    "missing_assignment": "The configuration gives no value for this variable.",
    "domain_violation": "The value is outside the variable's domain.",
    "unknown_assignment": "The configuration assigns a variable the module does not declare.",
    "module_mismatch": "The configuration does not name the module the gate uses.",
    "duplicate_assignment_path": "Two assignments give the same variable path; give each variable once.",
    "assignment_number_inexact": "The number has more digits than the digest can represent; write the shortest form, as a JSON writer prints it.",
}


def candidate_validity_issues(
    module: dict[str, Any],
    config: dict[str, Any],
    candidate_bundle: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """``Valid(candidate, M)`` of Definition 9.11, with the candidate bundle's configuration digest.

    Domain membership, structural constraints, and the derived (operational) preconditions
    against the module's pinned environment. Exploration budgets are not part of it and no
    solver is called. Any check that cannot be evaluated (an unresolved registry domain, a
    derived precondition that cannot be computed) is the issue ``configuration_unevaluable``:
    it is never read as a pass. With ``candidate_bundle`` the bundle's
    ``evaluation.config_digest`` must equal ``config_digest(config)``.

    Every issue has ``code``, ``message`` and one of ``path`` or ``constraint_index``. Messages
    name the check and the path and never repeat a configuration value."""
    check_declared_version(module)
    compiled = _compiled(module)
    report = _validate(compiled, module, config)
    unresolved = {path for path, domain in compiled.domains.items() if domain.unresolved}
    issues: list[dict[str, Any]] = []
    for path in sorted(unresolved):
        issues.append(
            {
                "code": "configuration_unevaluable",
                "path": path,
                "message": "The variable's domain is not resolved here, so membership cannot be checked.",
            }
        )
    for item in report["domains"]:
        path = item.get("path")
        if path in unresolved:
            continue
        code = str(item.get("code"))
        issues.append(
            {
                "code": code,
                "path": path,
                "message": _DOMAIN_MESSAGES.get(code, "The configuration does not satisfy the module."),
            }
        )
    for item in report["constraints"]:
        code = str(item.get("code"))
        entry: dict[str, Any] = {"code": code, "message": item.get("message") or "Structural constraint violated"}
        if "constraint_index" in item:
            entry["constraint_index"] = item["constraint_index"]
        else:
            entry["path"] = "constraints.structural"
        issues.append(entry)
    for item in check_derived_preconditions(module):
        path = ".".join(str(part) for part in item.get("path", []))
        if item.get("code") == "derived_constraint_violation":
            issues.append(
                {
                    "code": "derived_constraint_violation",
                    "path": path,
                    "message": "The pinned environment violates this derived precondition.",
                }
            )
        elif item.get("code") == "duplicate_assignment_path":
            issues.append({"code": "duplicate_assignment_path", "path": path, "message": _DOMAIN_MESSAGES["duplicate_assignment_path"]})
        else:
            issues.append(
                {
                    "code": "configuration_unevaluable",
                    "path": path,
                    "message": f"This derived precondition cannot be evaluated ({item.get('code')}).",
                }
            )
    if candidate_bundle is not None:
        issues.extend(_digest_issues(config, candidate_bundle))
    return issues


def _digest_issues(config: dict[str, Any], candidate_bundle: dict[str, Any]) -> list[dict[str, Any]]:
    path = "candidate.evaluation.config_digest"
    declared = (candidate_bundle.get("evaluation") or {}).get("config_digest")
    if declared is None:
        return [
            {
                "code": "config_digest_missing",
                "path": path,
                "message": "The candidate bundle does not state the digest of the configuration it measured.",
            }
        ]
    expected = config_digest(config)
    if expected is None:
        return [
            {
                "code": "configuration_unevaluable",
                "path": "assignments",
                "message": "The assignments cannot be written as JSON, so their digest cannot be computed.",
            }
        ]
    if declared != expected:
        return [
            {
                "code": "config_digest_mismatch",
                "path": path,
                "message": "The candidate bundle was measured on a different configuration from the one given.",
            }
        ]
    return []
