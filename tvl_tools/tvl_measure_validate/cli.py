import argparse
import json
from pathlib import Path

from tvl.configuration import load_configuration
from tvl.errors import TVLError
from tvl.loader import load
from tvl.lints import _uses_13_constructs
from tvl.measurement import load_measurement, validate_measurement
from tvl_tools.cli_utils import add_version_arg


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Validate a candidate configuration + measurement bundle against a TVL module: domains, structural "
            "constraints, derived preconditions, the bundle's config_digest, objectives and chance constraints"
        )
    )
    add_version_arg(parser)
    parser.add_argument("module", type=Path, help="TVL module YAML")
    parser.add_argument("config", type=Path, help="Configuration YAML")
    parser.add_argument("measurement", type=Path, help="Measurement bundle YAML")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    args = parser.parse_args()

    try:
        module = load(args.module)
        config = load_configuration(args.config)
        measurement = load_measurement(args.measurement)
        report = validate_measurement(module, config, measurement)
        report.update({
            "module": str(args.module),
            "config": str(args.config),
            "measurement": str(args.measurement),
        })

        if args.json:
            print(json.dumps(report, indent=2))
        else:
            if report["ok"]:
                print("Configuration + measurement bundle satisfy structural, operational, and chance requirements.")
            else:
                print("Validation failed.")
            print(f"Promotion-ready: {'yes' if report.get('promotion_ready') else 'no'}")
            if report.get("promotion_readiness"):
                print("- Promotion readiness issues:")
                for issue in report["promotion_readiness"]:
                    print(f"    {issue}")
            if not report["ok"]:
                if report["candidate_issues"]:
                    print("- Candidate configuration issues:")
                    for issue in report["candidate_issues"]:
                        where = issue.get("path", f"constraint #{issue.get('constraint_index')}")
                        print(f"    [{issue.get('code')}] {where}: {issue.get('message')}")
                if report["operational"]:
                    print("- Operational issues:")
                    for issue in report["operational"]:
                        print(f"    {issue}")
                if report["chance"]:
                    print("- Chance issues:")
                    for issue in report["chance"]:
                        print(f"    {issue}")

        if not report["ok"] or (_uses_13_constructs(module) and not report.get("promotion_ready")):
            raise SystemExit(2)
    except TVLError as exc:
        diag: dict = {
            "ok": False,
            "error": str(exc),
            "module": str(args.module),
            "config": str(args.config),
            "measurement": str(args.measurement),
        }
        if getattr(exc, "issues", None):
            diag["issues"] = exc.issues
        if getattr(exc, "code", None) == "unsupported_construct":
            diag["code"] = "unsupported_construct"
            diag["construct"] = getattr(exc, "construct", None)
        if args.json:
            print(json.dumps(diag, indent=2))
        else:
            if getattr(exc, "code", None) == "unsupported_construct":
                import sys

                print(f"unsupported_construct: {getattr(exc, 'construct', '')}", file=sys.stderr)
            print("Validation failed.")
            print(f"Error: {exc}")
            for issue in getattr(exc, "issues", None) or []:
                print(f"    {issue.get('path')}: {issue.get('message')}")
        raise SystemExit(2)


if __name__ == "__main__":
    main()
