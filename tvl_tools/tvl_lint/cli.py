import argparse
import sys
from pathlib import Path
from typing import Any

from tvl.lints import lint_module, lint_pack
from tvl.loader import is_pack_document
from tvl.versions import check_declared_version
from tvl.realizations import analyze_realizations, format_report
from tvl_tools.cli_utils import blocking_issues, add_common_args, format_issue_line, get_format, handle_error, load_yaml_safely, print_output, add_version_arg


def lint(doc: dict[str, Any], precision: int = 1000) -> list[dict[str, Any]]:
    """Run lint checks against a parsed TVL document (module or tvl_pack)."""
    if is_pack_document(doc):
        return lint_pack(doc)
    return lint_module(doc, precision=precision)


def text_renderer(data: dict[str, Any]) -> None:
    """Render lint issues in a human-friendly format."""
    issues = data.get("issues", [])
    if issues:
        for issue in issues:
            print(format_issue_line(issue))
    else:
        print("Lint checks passed.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Lint TVL YAML for common issues")
    add_version_arg(parser)
    parser.add_argument("file", type=Path, help="Path to TVL YAML file")
    parser.add_argument(
        "--precision",
        type=int,
        default=1000,
        help="Float precision factor P for SMT encoding (default: 1000). "
        "Higher values allow finer float distinctions but may increase solver time.",
    )
    parser.add_argument(
        "--realizations",
        action="store_true",
        help="Print the realization report of RFC 0013 (one row per requirement and promotion monitor) instead of the lint issues; "
        "exit 1 when a blocking requirement is not realized",
    )
    add_common_args(parser)
    args = parser.parse_args()

    try:
        doc = load_yaml_safely(args.file)
        if args.realizations:
            check_declared_version(doc)  # first, as in every other command
            if not isinstance(doc, dict) or is_pack_document(doc):
                raise ValueError("--realizations needs a TVL module")
            analysis = analyze_realizations(doc)
            status = analysis.exit_status()
            if get_format(args) == "json":
                print_output(
                    {
                        "ok": status == 0,
                        "file": str(args.file),
                        "applies": analysis.applies,
                        "rows": [{k: v for k, v in row.items() if k not in {"blocking", "missing_parts"}} for row in analysis.rows],
                        "issues": analysis.issues,
                        "notes": analysis.notes,
                        "exit_status": status,
                    },
                    "json",
                )
            else:
                print(format_report(analysis))
            sys.exit(status)
        if isinstance(doc, dict):
            issues = lint(doc, precision=args.precision)
        else:
            # A top-level YAML sequence, bare scalar, or empty file is not a TVL
            # module. Fail closed with an explicit issue instead of substituting
            # an empty mapping (which silently linted clean), staying consistent
            # with the sibling tvl-validate that rejects the same input.
            issues = [
                {
                    "code": "invalid_document",
                    "message": "TVL module must be a mapping at the top level",
                    "path": [],
                    "severity": "error",
                }
            ]

        out: dict[str, Any] = {
            "ok": not blocking_issues(issues),
            "file": str(args.file),
            "issues": issues,
        }
        if is_pack_document(doc):
            out["document_kind"] = "pack"

        print_output(out, get_format(args), text_renderer)

        if blocking_issues(issues):
            sys.exit(2)

    except Exception as exc:  # noqa: BLE001
        handle_error(exc, args)


if __name__ == "__main__":
    main()
