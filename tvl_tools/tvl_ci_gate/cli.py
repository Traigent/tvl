import argparse
import json
import sys
from pathlib import Path
from typing import Any

from tvl.configuration import candidate_validity_issues, load_configuration
from tvl.errors import SchemaError, TVLError
from tvl.lints import _uses_13_constructs, lint_module
from tvl.loader import load
from tvl.measurement import (
    evidence_identity_issues,
    load_measurement,
    normalize_measurement_bundle,
    pair_readiness_issues,
    prepare_measurement_bundle,
)
from tvl.promotion import epsilon_pareto_gate
from tvl.yaml_safe import safe_load

from tvl_tools.cli_utils import add_version_arg


def _refuse_unsupported(construct: str, use_json: bool) -> None:
    if use_json:
        diag = {
            "ok": False,
            "error": f"unsupported_construct: {construct}",
            "code": "unsupported_construct",
            "construct": construct,
        }
        print(json.dumps(diag, indent=2))
    else:
        print(f"unsupported_construct: {construct}", file=sys.stderr)
    raise SystemExit(2)


def load_yaml(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return safe_load(f)


def _load_full_module(path: Path) -> dict[str, Any]:
    """Schema-validate a full module through ``load``.

    On a schema failure the lint's error-severity issues are attached to the
    error, so a value the schema bounds (for example a chance-constraint
    threshold of 5) is still reported under its lint code. The error is always
    re-raised; a schema failure never yields a module.
    """
    try:
        return load(path)
    except SchemaError as exc:
        if getattr(exc, "code", None) == "unsupported_construct":
            raise
        try:
            doc = load_yaml(path)
            if isinstance(doc, dict):
                lint_errors = [i for i in lint_module(doc) if i.get("severity") == "error"]
                if lint_errors:
                    exc.issues = lint_errors  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            exc.note = "lint diagnostics unavailable"  # type: ignore[attr-defined]
        raise


def _qualify_issues(source: str, issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    qualified: list[dict[str, Any]] = []
    for issue in issues:
        enriched = dict(issue)
        enriched["source"] = source
        qualified.append(enriched)
    return qualified


def _coded_failure(code: str, text: str, issues: list[dict[str, Any]], warnings: list[dict[str, Any]], use_json: bool) -> None:
    """Print the error object of step 2 or 3 (RFC 0015 2.1) and exit 2. There is no ``decision``."""
    diag = {"ok": False, "code": code, "error": f"{code}: {text}", "issues": issues, "warnings": warnings}
    if use_json:
        print(json.dumps(diag, indent=2))
    else:
        print(diag["error"])
        for issue in issues:
            where = issue.get("path", f"constraint #{issue.get('constraint_index')}")
            print(f"- [{issue.get('code')}] {where}: {issue.get('message')}")
    raise SystemExit(2)


def _load_inputs(
    config_path: Path, incumbent_path: Path, candidate_path: Path
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Step 1: read the configuration and both bundles, reporting every schema issue of all three at once."""
    loaded: list[Any] = []
    issues: list[dict[str, Any]] = []
    for path, reader in (
        (config_path, load_configuration),
        (incumbent_path, load_measurement),
        (candidate_path, load_measurement),
    ):
        try:
            loaded.append(reader(path))
        except SchemaError as exc:
            if getattr(exc, "code", None) == "unsupported_construct":
                raise
            found = getattr(exc, "issues", None) or [{"path": "(file)", "message": str(exc)}]
            issues.extend({**issue, "source": str(path)} for issue in found)
        except TVLError as exc:
            issues.append({"path": "(file)", "message": str(exc), "source": str(path)})
    if issues:
        err = SchemaError("The configuration or a bundle is not well formed.")
        err.issues = issues  # type: ignore[attr-defined]
        raise err
    return loaded[0], loaded[1], loaded[2]


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Offline run of the promotion gate: checks the candidate's configuration and the evidence, "
            "then prints the decision (Promote, Reject, NoDecision or Error) and exits 0 only for Promote."
        )
    )
    add_version_arg(parser)
    parser.add_argument("module", type=Path, help="The TVL module (the composed module when organisation packs apply).")
    parser.add_argument("incumbent", type=Path, help="Incumbent measurement bundle.")
    parser.add_argument("candidate", type=Path, help="Candidate measurement bundle.")
    parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="The candidate's configuration. It must be valid for the module and match the candidate bundle's evaluation.config_digest.",
    )
    parser.add_argument("--json", action="store_true", help="Machine-readable output")
    args = parser.parse_args()
    incumbent_path, candidate_path = args.incumbent, args.candidate

    try:
        # Step 0: the module loads and passes its lint errors.
        module = _load_full_module(args.module)
        policy = module.get("promotion_policy", {}) or {}
        cli_warnings: list[dict[str, Any]] = []
        if "tvl" in module:
            lint_issues = lint_module(module)
            lint_errors = [i for i in lint_issues if i.get("severity") == "error"]
            if lint_errors:
                diag = {
                    "ok": False,
                    "error": (
                        "Module failed runtime lint checks."
                        if _uses_13_constructs(module)
                        else "Module failed lint checks."
                    ),
                    "issues": lint_issues,
                }
                print(json.dumps(diag, indent=2))
                raise SystemExit(2)
            cli_warnings.extend(i for i in lint_issues if i.get("severity") != "error")

        objectives = module.get("objectives", []) or []

        # Step 1: schema of the configuration and both bundles.
        config, incumbent_raw, candidate_raw = _load_inputs(args.config, incumbent_path, candidate_path)
        incumbent_norm = normalize_measurement_bundle(incumbent_raw)
        candidate_norm = normalize_measurement_bundle(candidate_raw)
        warnings = list(cli_warnings)

        # Step 2: Valid(candidate, M), including the candidate's configuration digest.
        validity = candidate_validity_issues(module, config, candidate_norm)
        if validity:
            _coded_failure(
                "invalid_configuration",
                "the candidate configuration is not valid for the module",
                validity,
                warnings,
                args.json,
            )

        # Step 3: the evidence names the evaluation the module pins.
        identity = evidence_identity_issues(module, incumbent_norm, "incumbent")
        identity.extend(evidence_identity_issues(module, candidate_norm, "candidate"))
        if identity:
            _coded_failure(
                "evidence_mismatch",
                "a bundle's evaluation block is missing or differs from what the module pins",
                identity,
                warnings,
                args.json,
            )

        # Step 4: the evidence is in one form and ready for a decision.
        incumbent, incumbent_readiness = prepare_measurement_bundle(module, incumbent_raw, role="incumbent")
        candidate, candidate_readiness = prepare_measurement_bundle(module, candidate_raw, role="candidate")
        readiness_issues = _qualify_issues(str(incumbent_path), incumbent_readiness)
        readiness_issues.extend(_qualify_issues(str(candidate_path), candidate_readiness))
        readiness_issues.extend(
            _qualify_issues(f"{incumbent_path} and {candidate_path}", pair_readiness_issues(module, incumbent, candidate))
        )
        if readiness_issues:
            diag = {
                "ok": False,
                "error": "Measurement bundles are not promotion-ready.",
                "warnings": warnings,
                "readiness_issues": readiness_issues,
            }
            print(json.dumps(diag, indent=2))
            raise SystemExit(2)

        # Step 5: the statistics.
        decision, evidence = epsilon_pareto_gate(
            incumbent=incumbent,
            candidate=candidate,
            policy=policy,
            objectives=objectives,
            requirements=module.get("requirements"),
            monitors=module.get("monitors"),
        )

        if decision == "Error":
            # Undefined check (e.g. zero_trials): an error, not Reject/NoDecision.
            diag = {
                "ok": False,
                "decision": "Error",
                "error": evidence.get("summary", {}).get("decision_reason", "Error"),
                "codes": evidence.get("summary", {}).get("chance_error_codes", []),
                "warnings": warnings,
                "evidence": evidence,
            }
            if args.json:
                print(json.dumps(diag, indent=2))
            else:
                print("Decision: Error")
                print(f"Reason: {diag['error']}")
            raise SystemExit(2)

        result = {
            "ok": decision == "Promote",
            "decision": decision,
            "warnings": warnings,
            "evidence": evidence,
        }

        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"Decision: {decision}")
            if _uses_13_constructs(module):
                # Names remain in evidence; render a complete closed explanation.
                reason = evidence.get("summary", {}).get("decision_reason", "").partition(":")[0]
                if reason.endswith("; superior on"):
                    reason = reason.removesuffix("; superior on") + "; at least one objective is superior"
                else:
                    reason = reason.removesuffix(" on")
                print(f"Reason: {reason}")
            else:
                print(f"Reason: {evidence.get('summary', {}).get('decision_reason', '')}")
            if evidence.get("promotion_monitors"):
                from tvl.requirement_verdict import gate_table

                print(gate_table(module, evidence["promotion_monitors"]))
            if warnings:
                print("Warnings:")
                for warning in warnings:
                    print(f"- [{warning.get('code', 'warning')}] {warning.get('message', '')}")
            print("== Evidence Summary ==")
            print(json.dumps(evidence.get("summary", {}), indent=2))

        if decision == "Promote":
            raise SystemExit(0)
        else:
            raise SystemExit(2)

    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        if getattr(e, "code", None) == "unsupported_construct":
            _refuse_unsupported(str(getattr(e, "construct", "")), args.json)
        diag: dict[str, Any] = {"ok": False, "error": str(e)}
        if getattr(e, "issues", None):
            diag["issues"] = e.issues  # type: ignore[attr-defined]
        if getattr(e, "note", None):
            diag["note"] = e.note  # type: ignore[attr-defined]
        print(json.dumps(diag, indent=2))
        sys.exit(2)


if __name__ == "__main__":
    main()
