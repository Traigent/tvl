"""Constraint text conformance cases K01 to K20 (RFC 0015 section 5).

Each case in ``conformance/cases/constraints`` is run through ``tvl-check-structural``,
``tvl-validate`` (its lint) and ``tvl-config-validate``; see the README next to the cases.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from tvl.configuration import validate_configuration
from tvl.lints import lint_module
from tvl_tools.tvl_check_structural import cli as check_cli

ROOT = Path(__file__).resolve().parents[1]
CASES = sorted((ROOT / "conformance" / "cases" / "constraints").glob("K*.yml"))


def _module(case: dict[str, Any], structural: list[str]) -> dict[str, Any]:
    module: dict[str, Any] = {
        "tvl": {"module": "conformance.constraints"},
        "tvl_version": "1.9",
        "environment": {"snapshot_id": "2026-12-01T00:00:00Z"},
        "evaluation_set": {"dataset": "test://constraints"},
        "tvars": case["tvars"],
        "objectives": [{"name": "quality", "direction": "maximize"}],
        "promotion_policy": {"dominance": "epsilon_pareto", "alpha": 0.05, "min_effect": {"quality": 0.01}},
    }
    if case.get("context") is not None:
        module["environment"]["context"] = case["context"]
    constraints: dict[str, Any] = {}
    if structural:
        # a string is an ``expr``; a mapping is written as it is ({when, then})
        constraints["structural"] = [{"expr": item} if isinstance(item, str) else item for item in structural]
    if case.get("derived"):
        constraints["derived"] = [{"require": text} for text in case["derived"]]
    if constraints:
        module["constraints"] = constraints
    return module


def _run_check_structural(module: dict[str, Any], tmp_path: Path) -> tuple[int, dict[str, Any]]:
    path = tmp_path / "module.tvl.yml"
    path.write_text(yaml.safe_dump(module), encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    old_argv = sys.argv
    sys.argv = ["tvl-check-structural", str(path), "--json"]
    code = 0
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                check_cli.main()
            except SystemExit as exc:
                code = int(exc.code or 0)
    finally:
        sys.argv = old_argv
    # Events are single-line JSON objects; the result is the last, indented object.
    text = out.getvalue()
    payload = json.loads(text[text.rindex("\n{\n") + 1 :]) if "\n{\n" in text else json.loads(text)
    return code, payload


def _config_result(module: dict[str, Any], assignments: dict[str, Any]) -> dict[str, Any]:
    return validate_configuration(module, {"module_id": "conformance.constraints", "assignments": assignments})


def _codes(report: dict[str, Any]) -> list[str]:
    return sorted(issue["code"] for part in ("domains", "constraints") for issue in report[part])


@pytest.mark.parametrize("case_path", CASES, ids=[p.stem for p in CASES])
def test_constraint_case(case_path: Path, tmp_path: Path) -> None:
    case = yaml.safe_load(case_path.read_text(encoding="utf-8"))
    module = _module(case, case.get("structural") or [])
    expect = case["expect"]

    want = expect["structural"]
    exit_code, payload = _run_check_structural(module, tmp_path)
    assert exit_code == want["exit"], payload
    assert payload["status"] == want["status"], payload
    if "code" in want:
        code = payload.get("code") or [issue["code"] for issue in payload.get("issues", [])][0]
        assert code == want["code"], payload
    for fragment in want.get("message_contains", []):
        assert fragment in payload["error"], payload
    if "assignment" in want:
        assert payload["assignment"] == want["assignment"], payload

    errors = sorted({i["code"] for i in lint_module(module) if i.get("severity") == "error"})
    assert errors == sorted(expect["validate"]["error_codes"])

    if "issues" in expect:
        # The three tools list the same issues, in the same order, with the same index and path.
        wanted = [[code, index, path] for code, index, path in expect["issues"]]
        linted = [
            [i["code"], i["constraint_index"], i["path"]]
            for i in lint_module(module)
            if i["path"][:2] == ["constraints", "structural"] and i.get("severity") == "error"
            and i["code"] != "constraint_value_out_of_domain"
        ]
        solved = [[i["code"], i["constraint_index"], i["path"]] for i in payload["issues"]]
        configured = [
            [i["code"], i["constraint_index"], i["path"]]
            for i in _config_result(module, {})["constraints"]
            if i["code"] != "constraint_failed"
        ]
        assert linted == solved == configured == wanted, (linted, solved, configured)
    if "operational" in expect:
        from tvl.operational import check_operational

        assert check_operational(module).ok is expect["operational"]["ok"]

    variant = _module(case, case["variant_structural"]) if "variant_structural" in case else None
    for config in expect.get("configs", []):
        report = _config_result(module, config["assignments"])
        assert report["ok"] is config["ok"], report
        if not config["ok"]:
            assert _codes(report) == sorted(config.get("codes", [])), report
        if variant is not None:
            assert _config_result(variant, config["assignments"])["ok"] is config["ok"]


def test_cases_cover_k01_to_k20() -> None:
    ids = {p.stem.split("-")[0].rstrip("ab") for p in CASES}
    assert ids == {f"K{n:02d}" for n in range(1, 21)}
