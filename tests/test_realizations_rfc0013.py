"""RFC 0013: Requirements and Realizations (static side: lints and the report)."""

from __future__ import annotations

import copy
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Dict, List

import pytest

from tvl.lints import lint_module
from tvl.realizations import (
    analyze_realizations,
    format_report,
    minimum_rate_bound_examples,
)
from tvl.yaml_safe import safe_load

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "spec/examples/realizations-1.8"
SHORT = EXAMPLES / "01-release-requirements.tvl.yml"
FULL = EXAMPLES / "02-release-requirements-realized.tvl.yml"

REALIZATION_CODES = {
    "requirement_not_realized",
    "realization_missing_implementation",
    "realization_missing_checker",
    "realization_checker_mismatch",
    "realization_too_few_examples",
    "realization_no_tuning_examples",
    "realization_holdout_not_declared",
    "realization_min_samples_required",
    "checker_not_realized",
    "realization_unknown_requirement",
    "realization_duplicate",
    "realization_duplicate_name",
    "realization_unknown_variable",
    "realization_invalid_code_ident",
    "realization_invalid_checker",
    "realization_examples_exceed_partition",
    "realization_unexpected_examples",
    "evaluation_set_dataset_not_identifier",
    "runtime_zero_tolerance_checker_source",
    "holdout_not_sealed",
    "realization_minimum_not_computable",
}


def load(path: Path) -> Dict[str, Any]:
    return safe_load(path.read_text())


def realized_doc() -> Dict[str, Any]:
    return load(FULL)


def short_doc() -> Dict[str, Any]:
    return load(SHORT)


def issues_of(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    return lint_module(doc)


def find(issues: List[Dict[str, Any]], code: str) -> List[Dict[str, Any]]:
    return [i for i in issues if i["code"] == code]


def real(doc: Dict[str, Any], requirement: str) -> Dict[str, Any]:
    return next(z for z in doc["realizations"] if z["requirement"] == requirement)


def req(doc: Dict[str, Any], name: str) -> Dict[str, Any]:
    return next(r for r in doc["requirements"] if r["name"] == name)


def mon(doc: Dict[str, Any], name: str) -> Dict[str, Any]:
    return next(m for m in doc["monitors"] if m["name"] == name)


def test_worked_example_files_are_the_documented_pair():
    assert issues_of(realized_doc()) == []
    codes = {i["code"] for i in issues_of(short_doc())}
    assert codes == {"realization_too_few_examples"}


# --- one focused case per static diagnostic -------------------------------------------------


def _no_realization(doc):
    doc["realizations"] = [z for z in doc["realizations"] if z["requirement"] != "R6"]


def _stale(doc):
    real(doc, "R4")["status"] = "stale"


def _absent_status(doc):
    del real(doc, "R4")["status"]


def _no_impl(doc):
    del real(doc, "R4")["implementation"]


def _empty_impl(doc):
    real(doc, "R4")["implementation"] = []


def _no_checker(doc):
    del real(doc, "R4")["checker"]


def _mismatch(doc):
    real(doc, "R4")["checker"] = "customer:M9"


def _checker_on_predicate(doc):
    doc["requirements"].append({"name": "R7", "kind": "zero_tolerance", "unit": "invocation",
                                "violation": {"pattern": "absence", "a": {"event": "tool_call", "tool": "x.y"}}})
    doc["monitors"].append({"name": "R7_gate", "requirement": "R7", "phase": "promotion",
                            "evidence": {"source": "evaluation_set"},
                            "decision": {"method": "exact_count_v1", "min_samples": 5}})
    doc["realizations"].append({"name": "R7_realization", "requirement": "R7", "status": "confirmed",
                                "implementation": [{"variable": "temperature"}], "checker": "customer:M1",
                                "examples": {"tuning": 5, "holdout": 5}})


def _no_tuning(doc):
    real(doc, "R4")["examples"]["tuning"] = 0


def _no_holdout_decl(doc):
    del doc["evaluation_set"]["holdout"]


def _no_min_samples(doc):
    del mon(doc, "R4_gate")["decision"]["min_samples"]


def _unknown_requirement(doc):
    real(doc, "R4")["requirement"] = "R99"


def _duplicate(doc):
    doc["realizations"].append(dict(copy.deepcopy(real(doc, "R4")), name="R4_again"))


def _duplicate_name(doc):
    real(doc, "R6")["name"] = "R4_realization"


def _unknown_variable(doc):
    real(doc, "R4")["implementation"][0] = {"variable": "no_such_knob"}


def _invalid_code(doc):
    real(doc, "R4")["implementation"][1] = {"code": "redact secrets please"}


def _invalid_checker(doc):
    real(doc, "R4")["checker"] = "bad id"


def _exceeds(doc):
    real(doc, "R4")["examples"]["holdout"] = 99


def _unexpected(doc):
    real(doc, "R6")["examples"] = {"tuning": 1, "holdout": 1}


def _dataset(doc):
    doc["evaluation_set"]["dataset"] = "my tuning set"


def _holdout_dataset(doc):
    doc["evaluation_set"]["holdout"]["dataset"] = "my holdout set"


def _zero_source(doc):
    mon(doc, "R4_gate")["evidence"] = {"source": "backend_trace_metadata"}


def _not_sealed(doc):
    doc["evaluation_set"]["holdout"]["sealed"] = False


def _checker_not_realized(doc):
    doc["requirements"].append({"name": "R7", "kind": "rate_bound", "unit": "invocation",
                                "violation": {"checker": "customer:M7", "label_in": ["failed"]}, "max_rate": 0.1})
    doc["monitors"].append({"name": "R7_gate", "requirement": "R7", "phase": "promotion",
                            "evidence": {"source": "evaluation_set"},
                            "decision": {"method": "clopper_pearson_rational_v2", "confidence": 0.95,
                                         "false_alarm_budget": 0.05}})


CASES: Dict[str, tuple[Callable[[Dict[str, Any]], None], str, str, str, List[str]]] = {
    # name: (mutation, code, requirement, severity, missing_part)
    "no-realization": (_no_realization, "requirement_not_realized", "R6", "error", ["implementation"]),
    "stale": (_stale, "requirement_not_realized", "R4", "error", []),
    "absent-status-is-stale": (_absent_status, "requirement_not_realized", "R4", "error", []),
    "no-implementation": (_no_impl, "realization_missing_implementation", "R4", "error", ["implementation"]),
    "empty-implementation": (_empty_impl, "realization_missing_implementation", "R4", "error", ["implementation"]),
    "no-checker": (_no_checker, "realization_missing_checker", "R4", "error", ["checker"]),
    "checker-mismatch": (_mismatch, "realization_checker_mismatch", "R4", "error", ["checker"]),
    "checker-on-predicate": (_checker_on_predicate, "realization_checker_mismatch", "R7", "error", ["checker"]),
    "no-tuning": (_no_tuning, "realization_no_tuning_examples", "R4", "error", ["examples"]),
    "holdout-not-declared": (_no_holdout_decl, "realization_holdout_not_declared", "R1", "error", ["examples"]),
    "min-samples-required": (_no_min_samples, "realization_min_samples_required", "R4", "error", ["examples"]),
    "unknown-requirement": (_unknown_requirement, "realization_unknown_requirement", "R99", "error", []),
    "duplicate": (_duplicate, "realization_duplicate", "R4", "error", []),
    "duplicate-name": (_duplicate_name, "realization_duplicate_name", None, "error", None),
    "unknown-variable": (_unknown_variable, "realization_unknown_variable", "R4", "error", None),
    "invalid-code-ident": (_invalid_code, "realization_invalid_code_ident", "R4", "error", None),
    "invalid-checker": (_invalid_checker, "realization_invalid_checker", "R4", "error", None),
    "exceeds-partition": (_exceeds, "realization_examples_exceed_partition", "R4", "error", None),
    "unexpected-examples": (_unexpected, "realization_unexpected_examples", "R6", "error", []),
    "dataset-not-identifier": (_dataset, "evaluation_set_dataset_not_identifier", None, "error", None),
    "holdout-dataset-not-identifier": (_holdout_dataset, "evaluation_set_dataset_not_identifier", None, "error", None),
    "zero-tolerance-checker-source": (_zero_source, "runtime_zero_tolerance_checker_source", None, "error", None),
    "not-sealed": (_not_sealed, "holdout_not_sealed", None, "warning", []),
    "checker-not-realized": (_checker_not_realized, "checker_not_realized", "R7", "error", ["checker"]),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_static_diagnostic(case):
    mutate, code, requirement, severity, missing = CASES[case]
    doc = realized_doc()
    mutate(doc)
    hits = find(issues_of(doc), code)
    assert hits, (code, [i["code"] for i in issues_of(doc)])
    hit = hits[0]
    assert hit["severity"] == severity
    if requirement is not None:
        assert hit["requirement"] == requirement
    if missing is not None:
        assert hit["missing_part"] == missing
    for field in ("code", "message", "path", "severity"):
        assert field in hit


def test_no_realization_names_every_applicable_part():
    doc = realized_doc()
    _no_realization(doc)
    hit = find(issues_of(doc), "requirement_not_realized")[0]
    assert hit["requirement"] == "R6" and hit["missing_part"] == ["implementation"]
    doc = realized_doc()
    doc["realizations"] = [z for z in doc["realizations"] if z["requirement"] != "R1"]
    hit = [i for i in find(issues_of(doc), "requirement_not_realized") if i["requirement"] == "R1"][0]
    assert hit["missing_part"] == ["implementation", "checker", "examples"]


def test_checker_only_in_among_is_outside_the_inventory():
    doc = realized_doc()
    _checker_not_realized(doc)
    req(doc, "R7")["violation"] = {"checker": "customer:M1", "label_in": ["failed"]}
    req(doc, "R7")["among"] = {"checker": "customer:M8", "label_in": ["failed"]}
    flagged = [i for i in issues_of(doc) if i["code"] == "checker_not_realized"]
    assert flagged == []  # M1 is named by R1's Realization; M8 is only in among


def test_clean_example_has_no_realization_diagnostic():
    assert not (REALIZATION_CODES & {i["code"] for i in issues_of(realized_doc())})


# --- the three "remove one part" cases ------------------------------------------------------


@pytest.mark.parametrize(
    "mutate,code,part",
    [
        (_no_impl, "realization_missing_implementation", "implementation"),
        (_no_checker, "realization_missing_checker", "checker"),
        (lambda d: real(d, "R4")["examples"].update(holdout=11), "realization_too_few_examples", "examples"),
    ],
)
def test_removing_one_part_names_the_requirement_and_the_part(mutate, code, part):
    doc = realized_doc()
    mutate(doc)
    hits = find(issues_of(doc), code)
    assert len(hits) == 1
    assert hits[0]["requirement"] == "R4"
    assert hits[0]["missing_part"] == [part]
    analysis = analyze_realizations(doc)
    row = next(r for r in analysis.rows if r["requirement"] == "R4")
    assert part in row["missing_part"]
    assert row["state"] != "realized"
    assert analysis.exit_status() == 1


# --- evidence rule: minimum k ---------------------------------------------------------------

MINIMUM_TABLE = {
    # limit: {confidence: minimum}
    "0.80": {"0.95": 14, "0.90": 11, "0.80": 8},
    "0.90": {"0.95": 29, "0.90": 22, "0.80": 16},
    "0.95": {"0.95": 59, "0.90": 45, "0.80": 32},
}


@pytest.mark.parametrize("limit", sorted(MINIMUM_TABLE))
@pytest.mark.parametrize("confidence", ["0.95", "0.90", "0.80"])
def test_minimum_k_table_cell(limit, confidence):
    expected = MINIMUM_TABLE[limit][confidence]
    theta = 1 - Fraction(limit)
    assert minimum_rate_bound_examples(theta, Fraction(confidence)) == expected
    # end to end: the lint accepts exactly the minimum and refuses one fewer
    for holdout, short in ((expected, False), (expected - 1, True)):
        doc = realized_doc()
        doc["evaluation_set"]["holdout"]["examples"] = 1000
        req(doc, "R1")["max_rate"] = float(theta)
        mon(doc, "R1_gate")["decision"]["confidence"] = float(confidence)
        real(doc, "R1")["examples"]["holdout"] = holdout
        hits = find(issues_of(doc), "realization_too_few_examples")
        assert bool(hits) is short, (limit, confidence, holdout)
        if short:
            assert hits[0]["minimum"] == expected and hits[0]["have"] == holdout


def test_minimum_k_is_exact_at_the_boundary():
    # 0.9^28 = 0.0523... > 0.05 and 0.9^29 = 0.0471... <= 0.05
    assert minimum_rate_bound_examples(Fraction(1, 10), Fraction(95, 100)) == 29
    assert minimum_rate_bound_examples(Fraction(0), Fraction(95, 100)) is None
    assert minimum_rate_bound_examples(Fraction(1, 10), Fraction(1)) is None


def test_min_samples_sets_the_minimum_above_n_star():
    doc = realized_doc()
    mon(doc, "R1_gate")["decision"]["min_samples"] = 35
    real(doc, "R1")["examples"]["holdout"] = 29
    hit = find(issues_of(doc), "realization_too_few_examples")[0]
    assert hit["minimum"] == 35 and hit["monitor"] == "R1_gate"


def test_several_monitors_take_the_maximum_and_name_the_setter():
    doc = realized_doc()
    doc["monitors"].append({
        "name": "R1_gate_90", "requirement": "R1", "phase": "promotion",
        "evidence": {"source": "evaluation_set"},
        "decision": {"method": "clopper_pearson_rational_v2", "confidence": 0.90, "false_alarm_budget": 0.05},
    })
    doc["monitors"].append({
        "name": "R1_gate_99", "requirement": "R1", "phase": "promotion",
        "evidence": {"source": "evaluation_set"},
        "decision": {"method": "clopper_pearson_rational_v2", "confidence": 0.99, "false_alarm_budget": 0.05},
    })
    rows = [r for r in analyze_realizations(doc).rows if r["requirement"] == "R1"]
    assert [r["monitor"] for r in rows] == ["R1_gate", "R1_gate_90", "R1_gate_99", "*"]
    assert [r["minimum"] for r in rows] == [29, 22, 44, 44]  # 0.9^44 <= 0.01 < 0.9^43
    real(doc, "R1")["examples"]["holdout"] = 40
    hit = find(analyze_realizations(doc).issues, "realization_too_few_examples")[0]
    assert hit["monitor"] == "R1_gate_99" and hit["minimum"] == 44


def test_zero_tolerance_needs_an_explicit_min_samples_and_uses_it_as_minimum():
    doc = realized_doc()
    real(doc, "R4")["examples"]["holdout"] = 11
    hit = find(issues_of(doc), "realization_too_few_examples")[0]
    assert hit["minimum"] == 12 and hit["requirement"] == "R4"


def test_aggregate_bound_has_no_example_minimum():
    doc = realized_doc()
    row = next(r for r in analyze_realizations(doc).rows if r["requirement"] == "R6")
    assert row["minimum"] == "-" and row["tuning"] == "-" and row["holdout"] == "-"
    assert row["checker"] == "cost_usd" and row["state"] == "realized"


# --- severity flip --------------------------------------------------------------------------


def test_blocks_promotion_false_turns_the_example_error_into_info():
    doc = short_doc()
    req(doc, "R1")["blocks_promotion"] = False
    hit = find(issues_of(doc), "realization_too_few_examples")[0]
    assert hit["severity"] == "info"
    analysis = analyze_realizations(doc)
    row = next(r for r in analysis.rows if r["requirement"] == "R1")
    assert row["blocks"] == "false" and row["state"] == "too_few_examples"
    assert analysis.exit_status() == 0
    assert not [i for i in issues_of(doc) if i["severity"] == "error"]


def test_checker_rows_stay_errors_when_not_blocking():
    doc = realized_doc()
    req(doc, "R4")["blocks_promotion"] = False
    _mismatch(doc)
    assert find(issues_of(doc), "realization_checker_mismatch")[0]["severity"] == "error"
    doc = realized_doc()
    req(doc, "R4")["blocks_promotion"] = False
    _no_checker(doc)
    assert find(issues_of(doc), "realization_missing_checker")[0]["severity"] == "error"
    doc = realized_doc()
    req(doc, "R4")["blocks_promotion"] = False
    del doc["realizations"][1]
    assert find(issues_of(doc), "checker_not_realized")[0]["severity"] == "error"
    assert find(issues_of(doc), "requirement_not_realized")[0]["severity"] == "info"


@pytest.mark.parametrize(
    "mutate,code",
    [
        (_no_impl, "realization_missing_implementation"),
        (_no_tuning, "realization_no_tuning_examples"),
        (_no_holdout_decl, "realization_holdout_not_declared"),
        (_no_min_samples, "realization_min_samples_required"),
        (_stale, "requirement_not_realized"),
    ],
)
def test_rows_marked_e_or_w_follow_blocks_promotion(mutate, code):
    doc = realized_doc()
    req(doc, "R4")["blocks_promotion"] = False
    mutate(doc)
    hits = [i for i in find(issues_of(doc), code) if i.get("requirement") == "R4"]
    assert hits and all(h["severity"] == "info" for h in hits)


def test_reference_errors_stay_errors_when_not_blocking():
    doc = realized_doc()
    req(doc, "R4")["blocks_promotion"] = False
    _unknown_variable(doc)
    assert find(issues_of(doc), "realization_unknown_variable")[0]["severity"] == "error"


# --- a Realization for a requirement without a promotion monitor ----------------------------


def test_no_monitor_realization_gets_reference_checks_only():
    doc = realized_doc()
    doc["requirements"].append({"name": "R8", "kind": "recovery_time", "unit": "episode", "of": "R1_prod", "within_hours": 24})
    doc["realizations"].append({"name": "R8_realization", "requirement": "R8", "status": "confirmed",
                                "implementation": [{"variable": "temperature"}]})
    analysis = analyze_realizations(doc)
    row = next(r for r in analysis.rows if r["requirement"] == "R8")
    assert row["state"] == "-" and row["missing_part"] == "-"
    assert not [i for i in analysis.issues if i.get("requirement") == "R8"]
    real(doc, "R8")["implementation"] = [{"variable": "nope"}]
    assert find(analyze_realizations(doc).issues, "realization_unknown_variable")


# --- version gating -------------------------------------------------------------------------


def _gate(doc, version):
    doc["tvl_version"] = version
    return [i["code"] for i in issues_of(doc)]


@pytest.mark.parametrize("version", ["1.3", "1.4", "1.5", "1.6", "1.7"])
def test_realizations_below_1_8_give_the_version_diagnostic(version):
    codes = _gate(realized_doc(), version)
    assert "declared_version_below_constructs" in codes
    assert not (REALIZATION_CODES & set(codes))


def test_1_8_is_accepted_and_older_files_keep_their_diagnostics():
    assert "declared_version_below_constructs" not in _gate(realized_doc(), "1.8")
    doc = realized_doc()
    # checker zero_tolerance: allowed only in 1.8
    assert "runtime_zero_tolerance_inexact" not in [i["code"] for i in issues_of(doc)]
    for version in ("1.3", "1.5", "1.7"):
        d = realized_doc()
        d["tvl_version"] = version
        codes = [i["code"] for i in issues_of(d)]
        assert "runtime_zero_tolerance_inexact" in codes


def _below(version, mutate):
    doc = realized_doc()
    doc["realizations"] = []
    doc["evaluation_set"] = {"dataset": "release_requirements_tuning"}
    doc["tvl_version"] = version
    mutate(doc)
    return [i["code"] for i in issues_of(doc)]


def test_each_1_8_construct_alone_is_gated():
    def blocks(doc):
        req(doc, "R1")["blocks_promotion"] = False

    def holdout(doc):
        doc["evaluation_set"]["holdout"] = {"dataset": "h"}

    def counts(doc):
        doc["evaluation_set"]["examples"] = 5

    def latency(doc):
        req(doc, "R6")["aggregate"]["metric"] = "latency_ms"

    for mutate in (blocks, holdout, counts, latency):
        codes = _below("1.7", mutate)
        assert "declared_version_below_constructs" in codes, mutate.__name__
    # a version-1.7 module with none of them is untouched
    doc = load(ROOT / "spec/examples/runtime-1.3/14-release-gate-on-eval-set.tvl.yml")
    doc["tvl_version"] = "1.7"
    assert "declared_version_below_constructs" not in [i["code"] for i in issues_of(doc)]


def test_latency_ms_aggregate_metric_is_1_8_only():
    doc = realized_doc()
    req(doc, "R6")["aggregate"]["metric"] = "latency_ms"
    assert "runtime_unknown_kind" not in [i["code"] for i in issues_of(doc)]
    doc["tvl_version"] = "1.7"
    codes = [i["code"] for i in issues_of(doc)]
    assert "runtime_unknown_kind" in codes and "declared_version_below_constructs" in codes


def test_promotion_aggregate_monitor_is_1_8_only():
    doc = realized_doc()
    assert "runtime_invalid_profile" not in [i["code"] for i in issues_of(doc)]
    doc["tvl_version"] = "1.7"
    codes = [i["code"] for i in issues_of(doc)]
    assert "runtime_invalid_profile" in codes and "declared_version_below_constructs" in codes


def test_checker_zero_tolerance_in_1_8_needs_an_allowed_source_only():
    doc = realized_doc()
    mon(doc, "R4_gate")["evidence"] = {"source": "customer_side"}
    codes = [i["code"] for i in issues_of(doc)]
    assert "runtime_zero_tolerance_checker_source" not in codes
    # metric predicate under zero_tolerance keeps its diagnostic in 1.8
    doc = realized_doc()
    req(doc, "R4")["violation"] = {"metric": "cost_usd", "exceeds": 1}
    assert "runtime_zero_tolerance_inexact" in [i["code"] for i in issues_of(doc)]


# --- report ---------------------------------------------------------------------------------

SHORT_REPORT = """\
requirement  monitor  limit_form       blocks  realization     impl  checker      tuning  holdout  minimum  limit  best_bound  pass_good  pass_limit  state             verdict           missing_part
R1           R1_gate  rate_bound       true    R1_realization  2     customer:M1  40      14       29       10.0%  19.3%       0.0%@5%    0.0%@10%    too_few_examples  design_too_small  examples
R4           R4_gate  zero_tolerance   true    R4_realization  2     customer:M4  22      12       12       0      22.1%       88.6%@1%   54.0%@5%    realized          not_shown         -
R6           R6_gate  aggregate_bound  true    R6_realization  1     cost_usd     -       -        -        -      -           -          -           realized          -                 -

error  realization_too_few_examples  requirement=R1 partition=holdout have=14 minimum=29 missing_part=examples
note   R1: design too small to pass: 14 Holdout examples, best-case upper bound 19.3 % against limit 10 %; 29 is the least that can be met, and a true 5 % failure rate passes 22.6 % of the time at 29 and 81.3 % at 179
exit status: 1"""

FULL_REPORT = """\
requirement  monitor  limit_form       blocks  realization     impl  checker      tuning  holdout  minimum  limit  best_bound  pass_good  pass_limit  state     verdict    missing_part
R1           R1_gate  rate_bound       true    R1_realization  2     customer:M1  40      29       29       10.0%  9.9%        22.6%@5%   4.7%@10%    realized  not_shown  -
R4           R4_gate  zero_tolerance   true    R4_realization  2     customer:M4  22      12       12       0      22.1%       88.6%@1%   54.0%@5%    realized  not_shown  -
R6           R6_gate  aggregate_bound  true    R6_realization  1     cost_usd     -       -        -        -      -           -          -           realized  -          -

note   R1: design is small: 29 Holdout examples, best-case upper bound 9.9 % against limit 10 %; a true 5 % failure rate passes 22.6 % of the time at 29 and 81.3 % at 179
exit status: 0"""


def test_report_text_matches_the_rfc_sample():
    assert format_report(analyze_realizations(short_doc())) == SHORT_REPORT
    assert format_report(analyze_realizations(realized_doc())) == FULL_REPORT


def _cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "tvl_tools.tvl_lint.cli", *args],
        capture_output=True, text=True, cwd=ROOT, check=False,
    )


@pytest.mark.parametrize("path,report,code", [(SHORT, SHORT_REPORT, 1), (FULL, FULL_REPORT, 0)])
def test_cli_realizations_output_and_exit_code(path, report, code):
    result = _cli("--realizations", str(path))
    assert result.returncode == code, result.stderr
    assert result.stdout.rstrip("\n") == report


def _validate_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "tvl_tools.tvl_validate.cli", *args],
        capture_output=True, text=True, cwd=ROOT, check=False,
    )


def test_non_blocking_finding_is_reported_not_refused(tmp_path):
    import json

    doc = short_doc()
    req(doc, "R1")["blocks_promotion"] = False
    path = tmp_path / "non-blocking.tvl.yml"
    path.write_text(json.dumps(doc))
    validated = _validate_cli(str(path))
    assert validated.returncode == 0, validated.stdout + validated.stderr
    assert "realization_too_few_examples" in validated.stdout + validated.stderr  # visible
    report = _cli("--realizations", str(path))
    assert report.returncode == 0, report.stderr
    assert "too_few_examples" in report.stdout
    assert "info   realization_too_few_examples" in report.stdout

    req(doc, "R1")["blocks_promotion"] = True
    path.write_text(json.dumps(doc))
    refused = _validate_cli(str(path))
    assert refused.returncode == 2, refused.stdout + refused.stderr
    assert "realization_too_few_examples" in refused.stdout + refused.stderr


def test_cli_realizations_json():
    import json

    result = _cli("--realizations", "--format", "json", str(SHORT))
    assert result.returncode == 1
    data = json.loads(result.stdout)
    assert data["exit_status"] == 1 and data["ok"] is False
    assert [r["state"] for r in data["rows"]] == ["too_few_examples", "realized", "realized"]


def test_lint_and_report_use_the_same_rows():
    for path in (SHORT, FULL):
        doc = load(path)
        lint_codes = sorted((i["code"], i.get("requirement")) for i in issues_of(doc) if i["code"] in REALIZATION_CODES)
        report_codes = sorted((i["code"], i.get("requirement")) for i in analyze_realizations(doc).issues if i["code"] in REALIZATION_CODES)
        assert lint_codes == report_codes


def test_module_below_1_8_lists_rows_with_no_state():
    doc = load(ROOT / "spec/examples/runtime-1.3/14-release-gate-on-eval-set.tvl.yml")
    analysis = analyze_realizations(doc)
    assert not analysis.applies
    assert analysis.issues == [] and analysis.exit_status() == 0
    assert {r["state"] for r in analysis.rows} == {"-"}


# --- existing examples are untouched --------------------------------------------------------


def test_existing_examples_get_no_realization_diagnostic():
    paths = [p for p in sorted((ROOT / "spec/examples").rglob("*.yml")) if "realizations-1.8" not in p.parts]
    paths += sorted((ROOT / "tvl_book/examples").glob("*.tvl.yml"))
    checked = 0
    for path in paths:
        doc = safe_load(path.read_text())
        if not isinstance(doc, dict) or "tvl" not in doc:
            continue
        codes = {i["code"] for i in lint_module(doc)}
        assert not (REALIZATION_CODES & codes), path
        assert analyze_realizations(doc).issues == [] or doc.get("tvl_version") == "1.8", path
        checked += 1
    assert checked > 20


def test_example_14_still_validates():
    result = subprocess.run(
        [sys.executable, "-m", "tvl_tools.tvl_validate.cli", str(ROOT / "spec/examples/runtime-1.3/14-release-gate-on-eval-set.tvl.yml")],
        capture_output=True, text=True, cwd=ROOT, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


# --- exact minimum, no cap (RFC 0013 2.6) -----------------------------------------------------


def _satisfies(theta: Fraction, confidence: Fraction, n: int) -> bool:
    return (1 - theta) ** n <= 1 - confidence


def test_minimum_has_no_cap_and_is_the_exact_smallest_n():
    # beyond the old 262144 stop; (1 - theta)^n is checked with exact Fractions at n and n - 1
    theta, confidence = Fraction("0.00001"), Fraction("0.95")
    n = minimum_rate_bound_examples(theta, confidence)
    assert n > 262_145
    assert _satisfies(theta, confidence, n) and not _satisfies(theta, confidence, n - 1)


def test_minimum_for_one_in_a_million_is_exact_and_fast():
    import time

    theta, confidence = Fraction("0.000001"), Fraction("0.95")
    start = time.perf_counter()
    n = minimum_rate_bound_examples(theta, confidence)
    assert time.perf_counter() - start < 2.0
    # The exact Fraction check of this n (true at n, false at n - 1) takes about 90 s, so it is run by hand;
    # the 0.00001 test above carries the same check in the suite.
    assert n == 2_995_731


def test_minimum_is_exact_when_the_quotient_is_an_integer():
    # (1/2)^3 = 1/8 exactly
    assert minimum_rate_bound_examples(Fraction(1, 2), Fraction(7, 8)) == 3
    assert minimum_rate_bound_examples(Fraction(1, 2), Fraction(3, 4)) == 2
    assert minimum_rate_bound_examples(Fraction(1, 10**30), Fraction(99, 100)) > 10**30


def test_holdout_262145_is_too_few_for_one_in_a_million():
    doc = realized_doc()
    doc["evaluation_set"]["holdout"]["examples"] = 3_000_000
    req(doc, "R1")["max_rate"] = 0.000001
    mon(doc, "R1_gate")["decision"]["confidence"] = 0.95
    real(doc, "R1")["examples"]["holdout"] = 262_145
    hit = find(issues_of(doc), "realization_too_few_examples")[0]
    assert hit["minimum"] == 2_995_731 and hit["have"] == 262_145
    real(doc, "R1")["examples"]["holdout"] = 2_995_731
    assert not find(issues_of(doc), "realization_too_few_examples")


# --- holdout and checker diagnostics agree with the report ---------------------------------------


def _aggregate_no_holdout(doc):
    del doc["evaluation_set"]["holdout"]


@pytest.mark.parametrize("requirement", ["R1", "R4", "R6"])  # rate_bound, zero_tolerance, aggregate_bound
def test_no_holdout_means_not_realized_with_examples_missing(requirement):
    doc = realized_doc()
    _aggregate_no_holdout(doc)
    result = analyze_realizations(doc)
    declared = [i for i in result.issues if i["code"] == "realization_holdout_not_declared"]
    assert {i["requirement"] for i in declared} >= {requirement}
    for issue in declared:
        row = next(r for r in result.rows if r["requirement"] == issue["requirement"])
        assert row["state"] == "not_realized"
        assert "examples" in row["missing_part"].split(",")


def test_no_holdout_emitted_without_a_realization_too():
    doc = realized_doc()
    _aggregate_no_holdout(doc)
    doc["realizations"] = []
    result = analyze_realizations(doc)
    for issue in find(result.issues, "realization_holdout_not_declared"):
        row = next(r for r in result.rows if r["requirement"] == issue["requirement"])
        assert row["state"] == "not_realized" and "examples" in row["missing_part"].split(",")


def test_holdout_not_sealed_is_independent_of_the_declaration():
    doc = realized_doc()
    _aggregate_no_holdout(doc)
    codes = {i["code"] for i in issues_of(doc)}
    assert {"realization_holdout_not_declared", "holdout_not_sealed"} <= codes
    sealed = [i for i in find(issues_of(doc), "holdout_not_sealed")]
    assert len(sealed) == len(doc["monitors"]) - len([m for m in doc["monitors"] if m.get("phase") != "promotion"])


def test_checker_mismatch_is_reported_even_when_the_id_is_invalid():
    doc = realized_doc()
    req(doc, "R4")["violation"]["checker"] = "customer:M1"
    real(doc, "R4")["checker"] = "bad"
    codes = {i["code"] for i in issues_of(doc) if i.get("requirement") == "R4"}
    assert {"realization_checker_mismatch", "realization_invalid_checker"} <= codes


def test_sealed_warning_covers_a_monitor_whose_requirement_is_unknown():
    doc = realized_doc()
    del doc["evaluation_set"]["holdout"]
    doc["monitors"].append({"name": "ghost_gate", "requirement": "R99", "phase": "promotion",
                            "evidence": {"source": "evaluation_set"},
                            "decision": {"method": "exact_count_v1", "min_samples": 5}})
    codes = [i["code"] for i in issues_of(doc)]
    sealed = [i for i in find(issues_of(doc), "holdout_not_sealed") if i["path"] == ["monitors", len(doc["monitors"]) - 1]]
    assert len(sealed) == 1 and sealed[0]["requirement"] == "R99", codes


def test_checker_mismatch_is_reported_for_a_stale_realization():
    doc = realized_doc()
    z = real(doc, "R4")
    own = req(doc, "R4")["violation"]["checker"]
    z["status"] = "stale"
    z["checker"] = "bad"
    codes = [i["code"] for i in issues_of(doc)]
    assert "realization_invalid_checker" in codes and "realization_checker_mismatch" in codes
    z["checker"] = "customer:M2"
    assert find(issues_of(doc), "realization_checker_mismatch")
    z["checker"] = own
    assert not find(issues_of(doc), "realization_checker_mismatch")
