"""RFC 0013: Requirements and Realizations (gate side: blocks_promotion, checker zero_tolerance,
promotion aggregates, count binding, refusal of unrealized modules)."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from tests.gate_inputs import write_inputs
from tvl.canonical import RuntimeClosedError
from tvl.lints import lint_module
from tvl.measurement import prepare_measurement_bundle
from tvl.promotion import epsilon_pareto_gate
from tvl.promotion_monitor import evaluate_promotion_monitor
from tvl.schema import measurement_validator
from tvl.yaml_safe import safe_load

ROOT = Path(__file__).resolve().parents[1]
FULL = ROOT / "spec/examples/realizations-1.8/02-release-requirements-realized.tvl.yml"
SHORT = ROOT / "spec/examples/realizations-1.8/01-release-requirements.tvl.yml"
TWIN = ROOT / "spec/examples/realizations-1.8/03-release-gate-on-eval-set.tvl.yml"

INCUMBENT = {"objective_values": {"quality": {"samples": [0.8, 0.81, 0.79, 0.8, 0.82, 0.8, 0.79, 0.81, 0.8, 0.8]}}}
CANDIDATE_QUALITY = {"quality": {"samples": [0.9, 0.91, 0.89, 0.9, 0.92, 0.9, 0.89, 0.91, 0.9, 0.9]}}

# R1: rate_bound 0.10 at confidence 0.95 (minimum 29); R4: checker zero_tolerance (min_samples 12); R6: mean cost <= 0.05.
GOOD_OUTCOMES: Dict[str, Dict[str, Any]] = {
    "R1_gate": {"n": 29, "k": 0, "u": 0, "pl": 0, "complete": True},
    "R4_gate": {"n": 12, "k": 0, "u": 0, "pl": 0, "complete": True},
    "R6_gate": {"n": 40, "sum": "1.9", "complete": True},
}


def module() -> Dict[str, Any]:
    return safe_load(FULL.read_text())


def req(doc: Dict[str, Any], name: str) -> Dict[str, Any]:
    return next(r for r in doc["requirements"] if r["name"] == name)


def mon(doc: Dict[str, Any], name: str) -> Dict[str, Any]:
    return next(m for m in doc["monitors"] if m["name"] == name)


def real(doc: Dict[str, Any], requirement: str) -> Dict[str, Any]:
    return next(z for z in doc["realizations"] if z["requirement"] == requirement)


def outcomes(**changes: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out = copy.deepcopy(GOOD_OUTCOMES)
    for name, value in changes.items():
        if value is None:
            out.pop(name)
        else:
            out[name] = value
    return out


def bundle(monitor_outcomes: Dict[str, Any]) -> Dict[str, Any]:
    return {"objective_values": CANDIDATE_QUALITY, "monitor_outcomes": monitor_outcomes}


def named(doc: Dict[str, Any], evidence: Dict[str, Any]) -> Dict[str, Any]:
    """The bundle declares the module it was measured for (RFC 0015 2.2)."""
    return {"module_id": doc["tvl"]["module"], **evidence}


def readiness(doc: Dict[str, Any], monitor_outcomes: Dict[str, Any]) -> List[Dict[str, Any]]:
    return prepare_measurement_bundle(doc, named(doc, bundle(monitor_outcomes)), role="candidate")[1]


def gate(doc: Dict[str, Any], monitor_outcomes: Dict[str, Any]):
    incumbent, inc_ready = prepare_measurement_bundle(doc, named(doc, INCUMBENT), role="incumbent")
    candidate, cand_ready = prepare_measurement_bundle(doc, named(doc, bundle(monitor_outcomes)), role="candidate")
    assert inc_ready == [] and cand_ready == [], (inc_ready, cand_ready)
    return epsilon_pareto_gate(
        incumbent=incumbent,
        candidate=candidate,
        policy=doc["promotion_policy"],
        objectives=doc["objectives"],
        requirements=doc["requirements"],
        monitors=doc["monitors"],
    )


def codes(doc: Dict[str, Any]) -> set:
    return {i["code"] for i in lint_module(doc)}


def test_worked_example_gate_baseline_promotes():
    doc = module()
    assert readiness(doc, GOOD_OUTCOMES) == []
    decision, evidence = gate(doc, GOOD_OUTCOMES)
    assert decision == "Promote"
    assert {n: r["verdict"] for n, r in evidence["promotion_monitors"].items()} == {
        "R1_gate": "MET", "R4_gate": "MET", "R6_gate": "MET",
    }


def test_gate_evidence_carries_the_requirement_verdict_fields():
    decision, evidence = gate(module(), GOOD_OUTCOMES)
    assert decision == "Promote"
    assert "non_blocking_not_met" not in evidence["summary"]
    r1 = evidence["promotion_monitors"]["R1_gate"]
    assert {k: r1[k] for k in ("requirement", "limit", "upper_bound", "lower_bound", "minimum", "pass_good", "pass_limit", "requirement_verdict")} == {
        "requirement": "R1", "limit": "10.0%", "upper_bound": "9.9%", "lower_bound": "0.0%", "minimum": "29",
        "pass_good": "22.6%@5%", "pass_limit": "4.7%@10%", "requirement_verdict": "met",
    }
    assert evidence["promotion_monitors"]["R6_gate"]["requirement_verdict"] == "met"
    assert evidence["promotion_monitors"]["R6_gate"]["limit"] == "-"


# --- 1. blocks_promotion --------------------------------------------------------------------


def test_non_blocking_breach_is_reported_and_left_out_of_the_join():
    doc = module()
    req(doc, "R1")["blocks_promotion"] = False
    assert [i for i in lint_module(doc) if i["severity"] == "error"] == []
    breached = outcomes(R1_gate={"n": 29, "k": 10, "u": 0, "pl": 0, "complete": True})
    decision, evidence = gate(doc, breached)
    assert decision == "Promote"
    r1 = evidence["promotion_monitors"]["R1_gate"]
    assert r1["verdict"] == "BREACHED" and r1["blocks_promotion"] is False
    assert evidence["promotion_monitors"]["R4_gate"]["verdict"] == "MET"
    assert "blocks_promotion" not in evidence["promotion_monitors"]["R4_gate"]
    assert "non_blocking_not_met" not in evidence["summary"]
    assert r1["requirement_verdict"] == "not_met"


def test_the_same_breach_rejects_when_the_requirement_blocks():
    doc = module()
    decision, evidence = gate(doc, outcomes(R1_gate={"n": 29, "k": 10, "u": 0, "pl": 0, "complete": True}))
    assert decision == "Reject"
    assert "non_blocking_not_met" not in evidence["summary"]


def test_non_blocking_unknown_is_reported_not_joined():
    doc = module()
    req(doc, "R4")["blocks_promotion"] = False
    decision, evidence = gate(doc, outcomes(R4_gate={"n": 12, "k": 0, "u": 0, "pl": 0, "complete": False}))  # UNKNOWN(incomplete)
    assert decision == "Promote"
    assert evidence["promotion_monitors"]["R4_gate"]["reason"] == "incomplete"
    assert "non_blocking_not_met" not in evidence["summary"]
    assert evidence["promotion_monitors"]["R4_gate"]["requirement_verdict"] == "NoDecision(incomplete)"


def test_blocking_monitor_still_decides_next_to_a_non_blocking_one():
    doc = module()
    req(doc, "R1")["blocks_promotion"] = False
    decision, _ = gate(doc, outcomes(R1_gate={"n": 29, "k": 10, "u": 0, "pl": 0, "complete": True}, R4_gate={"n": 12, "k": 1, "u": 0, "pl": 0, "complete": True}))
    assert decision == "Reject"


def test_non_blocking_requirement_keeps_the_count_binding():
    doc = module()
    req(doc, "R1")["blocks_promotion"] = False
    issues = readiness(doc, outcomes(R1_gate={"n": 28, "k": 0, "u": 0, "pl": 0, "complete": True}))
    assert [i["code"] for i in issues] == ["realization_count_mismatch"]


def test_blocks_promotion_needs_1_8():
    doc = module()
    doc["tvl_version"] = "1.7"
    req(doc, "R1")["blocks_promotion"] = False
    assert "declared_version_below_constructs" in codes(doc)


# --- 2. checker-based zero_tolerance --------------------------------------------------------


@pytest.mark.parametrize(
    "outcome,verdict,reason",
    [
        ({"n": 12, "k": 0, "u": 0, "pl": 0, "complete": True}, "MET", None),
        ({"n": 12, "k": 1, "u": 0, "pl": 0, "complete": True}, "BREACHED", None),          # row 3
        ({"n": 12, "k": 1, "u": 0, "pl": 0, "complete": False}, "UNKNOWN", "incomplete"),   # row 2 before row 3
        ({"n": 12, "k": 0, "u": 0, "pl": 0, "complete": False}, "UNKNOWN", "incomplete"),   # row 2
        ({"n": 11, "k": 0, "u": 0, "pl": 0, "complete": True}, "UNKNOWN", "insufficient"),  # row 4
        ({"n": 12, "k": 0, "pl": 0, "u": 1, "complete": True}, "UNKNOWN", "engine_required"),  # row 1
        ({"n": 12, "k": 1, "u": 0, "pl": 1, "complete": True}, "UNKNOWN", "engine_required"),
    ],
)
def test_checker_zero_tolerance_uses_the_existing_gate_rows(outcome, verdict, reason):
    doc = module()
    result = evaluate_promotion_monitor(req(doc, "R4"), mon(doc, "R4_gate"), outcome)
    assert (result["verdict"], result["reason"]) == (verdict, reason)


def test_checker_zero_tolerance_gates_end_to_end():
    doc = module()
    assert gate(doc, GOOD_OUTCOMES)[0] == "Promote"
    assert gate(doc, outcomes(R4_gate={"n": 12, "k": 1, "u": 0, "pl": 0, "complete": True}))[0] == "Reject"


def test_checker_zero_tolerance_is_valid_in_1_8_and_refused_below():
    doc = module()
    assert "runtime_zero_tolerance_inexact" not in codes(doc)
    for version in ("1.3", "1.5", "1.7"):
        old = module()
        old["tvl_version"] = version
        found = codes(old)
        assert "declared_version_below_constructs" in found, version
        assert "runtime_zero_tolerance_inexact" in found, version


def test_checker_zero_tolerance_other_source_has_its_own_code():
    doc = module()
    mon(doc, "R4_gate")["evidence"] = {"source": "backend_trace_metadata"}
    assert "runtime_zero_tolerance_checker_source" in codes(doc)


def test_compile_runtime_accepts_a_checker_zero_tolerance_module(tmp_path):
    checkers = {"format": "tvl-checker-registry/1", "checkers": [
        {"checker": "customer:M1", "labels": ["passed", "failed"]},
        {"checker": "customer:M4", "labels": ["passed", "failed"]},
    ]}
    template = subprocess.run(
        [sys.executable, "-m", "tvl_tools.tvl_compile_runtime.cli", str(FULL), "--emit-token-map-template"],
        capture_output=True, text=True, cwd=ROOT, check=True,
    )
    token_map = json.loads(template.stdout)
    for i, token in enumerate(token_map["tokens"]):
        token["hosted"] = ("customer:" + f"{i:064x}") if token["namespace"] == "checker" else f"opaque_{i}"
    (tmp_path / "tokens.json").write_text(json.dumps(token_map))
    (tmp_path / "checkers.json").write_text(json.dumps(checkers))
    result = subprocess.run(
        [sys.executable, "-m", "tvl_tools.tvl_compile_runtime.cli", str(FULL), "--token-map", str(tmp_path / "tokens.json"),
         "--checkers", str(tmp_path / "checkers.json"), "--out-dir", str(tmp_path / "out"), "--format", "json"],
        capture_output=True, text=True, cwd=ROOT, check=False,
    )
    report = json.loads(result.stdout)
    assert report["ok"] is True and report["issues"] == [], result.stdout


# --- 3. promotion aggregate_bound -----------------------------------------------------------


def aggregate_verdict(doc: Dict[str, Any], outcome: Dict[str, Any]) -> Dict[str, Any]:
    return evaluate_promotion_monitor(req(doc, "R6"), mon(doc, "R6_gate"), outcome)


@pytest.mark.parametrize(
    "total,verdict",
    [("1.9", "MET"), ("2", "MET"), ("2.0", "MET"), ("2.0000000000000000000001", "BREACHED"), ("2.01", "BREACHED"), ("0", "MET")],
)
def test_mean_compares_sum_with_bound_times_n(total, verdict):
    doc = module()  # mean <= 0.05, n = 40: the limit on the sum is exactly 2
    result = aggregate_verdict(doc, {"n": 40, "sum": total, "complete": True})
    assert result["verdict"] == verdict
    assert result["mapped_decision"] == {"MET": "pass", "BREACHED": "Reject"}[verdict]


def test_sum_compares_sum_with_the_bound_itself():
    doc = module()
    req(doc, "R6")["aggregate"]["op"] = "sum"
    assert aggregate_verdict(doc, {"n": 40, "sum": "0.05", "complete": True})["verdict"] == "MET"
    assert aggregate_verdict(doc, {"n": 40, "sum": "0.0500000000000001", "complete": True})["verdict"] == "BREACHED"
    assert aggregate_verdict(doc, {"n": 1000, "sum": "1.9", "complete": True})["verdict"] == "BREACHED"


def test_gte_bound_and_exact_equality():
    doc = module()
    req(doc, "R6")["aggregate"].update({"op": "mean", "metric": "score"})
    req(doc, "R6")["bound"] = {"gte": "0.5"}
    assert aggregate_verdict(doc, {"n": 4, "sum": "2", "complete": True})["verdict"] == "MET"
    assert aggregate_verdict(doc, {"n": 4, "sum": "1.99", "complete": True})["verdict"] == "BREACHED"


def test_a_third_is_compared_without_rounding():
    doc = module()
    req(doc, "R6")["bound"] = {"lte": "0.3333333333333333333333"}
    assert aggregate_verdict(doc, {"n": 3, "sum": "0.9999999999999999999999", "complete": True})["verdict"] == "MET"
    assert aggregate_verdict(doc, {"n": 3, "sum": "0.9999999999999999999999001", "complete": True})["verdict"] == "BREACHED"


@pytest.mark.parametrize(
    "outcome,reason",
    [
        ({"n": 40, "sum": "1.9", "complete": False}, "incomplete"),
        ({"n": 0, "sum": "0", "complete": False}, "incomplete"),            # incomplete wins over empty
        ({"n": 0, "sum": "0", "complete": True}, "insufficient"),
        ({"n": 40, "sum": "9" * 300, "complete": True}, "aggregate_precision_limit"),
        ({"n": 40, "sum": "1." + "0" * 300, "complete": True}, "aggregate_precision_limit"),
        ({"n": 40, "sum": "1e3", "complete": True}, "aggregate_precision_limit"),
        ({"n": 40, "sum": "-1", "complete": True}, "aggregate_precision_limit"),
        ({"n": 40, "sum": "", "complete": True}, "aggregate_precision_limit"),
    ],
)
def test_aggregate_unknown_reasons(outcome, reason):
    doc = module()
    result = aggregate_verdict(doc, outcome)
    assert (result["verdict"], result["reason"], result["mapped_decision"]) == ("UNKNOWN", reason, "NoDecision")


def test_overlong_sum_is_incomplete_not_a_precision_limit_when_incomplete():
    doc = module()
    assert aggregate_verdict(doc, {"n": 40, "sum": "9" * 300, "complete": False})["reason"] == "incomplete"


def test_aggregate_outcome_with_a_wrong_shape_is_refused_closed():
    doc = module()
    for bad in ({"n": 40, "sum": 1.9, "complete": True}, {"n": -1, "sum": "1", "complete": True}, {"n": 40, "sum": "1", "complete": "yes"}):
        with pytest.raises(RuntimeClosedError):
            aggregate_verdict(doc, bad)


def test_aggregate_gates_end_to_end():
    doc = module()
    decision, evidence = gate(doc, GOOD_OUTCOMES)
    assert decision == "Promote" and evidence["promotion_monitors"]["R6_gate"]["counts"] == {"n": 40, "sum": "1.9", "complete": True}
    assert gate(doc, outcomes(R6_gate={"n": 40, "sum": "2.5", "complete": True}))[0] == "Reject"
    assert gate(doc, outcomes(R6_gate={"n": 40, "sum": "1.9", "complete": False}))[0] == "NoDecision"
    assert gate(doc, outcomes(R6_gate={"n": 0, "sum": "0", "complete": True}))[0] == "NoDecision"
    decision, evidence = gate(doc, outcomes(R6_gate={"n": 40, "sum": "9" * 300, "complete": True}))
    assert decision == "NoDecision" and evidence["promotion_monitors"]["R6_gate"]["reason"] == "aggregate_precision_limit"


def test_aggregate_with_counts_or_counts_with_aggregate_shape_are_not_ready():
    doc = module()
    as_counts = readiness(doc, outcomes(R6_gate={"n": 40, "k": 0, "u": 0, "pl": 0, "complete": True}))
    assert [(i["code"], i["monitor"]) for i in as_counts] == [("missing_monitor_counts", "R6_gate")]
    as_aggregate = readiness(doc, outcomes(R1_gate={"n": 29, "sum": "0", "complete": True}))
    assert [(i["code"], i["monitor"]) for i in as_aggregate] == [("missing_monitor_counts", "R1_gate")]
    assert [i["code"] for i in readiness(doc, outcomes(R6_gate=None))] == ["missing_monitor_counts"]


def test_promotion_aggregate_monitor_is_refused_below_1_8():
    doc = module()
    doc["tvl_version"] = "1.5"
    found = codes(doc)
    assert {"declared_version_below_constructs", "runtime_invalid_profile"} <= found


def test_schema_admits_the_aggregate_outcome_and_keeps_the_count_shape():
    validator = measurement_validator()

    def ok(outcome: Dict[str, Any]) -> bool:
        return not list(validator.iter_errors({"objective_values": {"quality": {"samples": [1.0]}}, "monitor_outcomes": {"m": outcome}}))

    assert ok({"n": 40, "sum": "1.9", "complete": True})
    assert ok({"n": 0, "sum": "0", "complete": False})
    assert ok({"n": 40, "sum": "9" * 300, "complete": True})  # an overlong sum reaches the gate
    assert not ok({"n": 40, "sum": 1.9, "complete": True})
    assert ok({"n": 40, "sum": "1e3", "complete": True})  # a malformed encoding reaches the evaluator (RFC 0013 2.2(2))
    assert ok({"n": 40, "sum": "-1", "complete": True})
    assert not ok({"n": 40, "sum": "1.9"})
    assert not ok({"n": 40, "sum": "1.9", "complete": True, "k": 0})
    assert not ok({"n": 40, "sum": "1.9", "complete": True, "u": 0})
    # the existing {n, k, ...} shape is unchanged
    assert ok({"n": 29, "k": 0, "u": 0, "pl": 0}) and ok({"n": 29, "k": 0, "u": 0, "pl": 0, "complete": True})
    assert not ok({"n": 29}) and not ok({"n": 29, "k": 0, "u": 0, "pl": 0, "extra": 1}) and not ok({"n": 29, "k": "0"})


def test_measurement_schema_copies_are_identical():
    canonical = (ROOT / "spec/grammar/tvl-measurement.schema.json").read_bytes()
    for copy_path in ("website/client/public/schemas", "website/client/public/docs"):
        assert (ROOT / copy_path / "tvl-measurement.schema.json").read_bytes() == canonical, copy_path


def test_deploy_if_promoted_is_authorized_by_a_1_8_promotion_aggregate_monitor():
    doc = module()
    doc["monitors"].append({
        "name": "R6_spend", "requirement": "R6", "phase": "runtime",
        "evidence": {"source": "customer_side", "deployment_environment": "production"},
        "window": {"tumbling_hours": 24, "grace_minutes": 30},
        "decision": {"method": "exact_aggregate_v1"},
        "episode": {"closure_windows": 2, "closure_max_age_hours": 72},
    })
    doc["responses"] = [{"name": "repair", "rules": [{
        "id": "fix", "trigger": {"monitor": "R6_spend", "event": "episode_opened"},
        "do": "optimize", "approval": "human", "deploy": "if_promoted",
    }]}]
    assert "response_deploy_without_promotion_monitor" not in codes(doc)
    doc["monitors"] = [m for m in doc["monitors"] if m["name"] != "R6_gate"]
    doc["realizations"] = [z for z in doc["realizations"] if z["requirement"] != "R6"]
    assert "response_deploy_without_promotion_monitor" in codes(doc)


# --- 4. count binding -----------------------------------------------------------------------


@pytest.mark.parametrize("n", [28, 30, 0])
def test_n_must_equal_the_holdout_count_without_among(n):
    doc = module()
    issues = readiness(doc, outcomes(R1_gate={"n": n, "k": 0, "u": 0, "pl": 0, "complete": True}))
    assert [(i["code"], i["monitor"], i["requirement"]) for i in issues] == [("realization_count_mismatch", "R1_gate", "R1")]


def test_equal_n_is_accepted_and_zero_tolerance_is_bound_too():
    doc = module()
    assert readiness(doc, GOOD_OUTCOMES) == []
    issues = readiness(doc, outcomes(R4_gate={"n": 13, "k": 0, "u": 0, "pl": 0, "complete": True}))
    assert [(i["code"], i["monitor"]) for i in issues] == [("realization_count_mismatch", "R4_gate")]


def test_count_mismatch_is_refused_by_ci_gate_like_missing_counts(tmp_path):
    for outcome, code in ((outcomes(R1_gate={"n": 28, "k": 0, "u": 0, "pl": 0, "complete": True}), "realization_count_mismatch"),
                          (outcomes(R1_gate=None), "missing_monitor_counts")):
        sub = tmp_path / code
        sub.mkdir()
        result = run_gate_cli(FULL, sub, outcome)
        assert result.returncode == 2, result.stdout + result.stderr
        report = json.loads(result.stdout)
        assert report["error"] == "Measurement bundles are not promotion-ready."
        assert [i["code"] for i in report["readiness_issues"]] == [code]


def among_module() -> Dict[str, Any]:
    doc = module()
    req(doc, "R1")["among"] = {"checker": "customer:M9", "label_in": ["failed"]}
    mon(doc, "R1_gate")["decision"]["min_samples"] = 10
    return doc


def test_among_binding_n_at_most_the_count():
    doc = among_module()
    assert [i for i in lint_module(doc) if i["severity"] == "error"] == []
    for n, expect in ((29, []), (20, []), (30, ["realization_count_mismatch"]), (1000, ["realization_count_mismatch"])):
        issues = readiness(doc, outcomes(R1_gate={"n": n, "k": 0, "u": 0, "pl": 0, "complete": True}))
        assert [i["code"] for i in issues] == expect, n


def test_among_below_min_samples_is_insufficient_and_never_promotes():
    doc = among_module()
    decision, evidence = gate(doc, outcomes(R1_gate={"n": 9, "k": 0, "u": 0, "pl": 0, "complete": True}))
    result = evidence["promotion_monitors"]["R1_gate"]
    assert (result["verdict"], result["reason"]) == ("UNKNOWN", "insufficient")
    assert decision == "NoDecision"


def test_among_between_min_samples_and_minimum_is_inconclusive_at_k_zero():
    doc = among_module()
    decision, evidence = gate(doc, outcomes(R1_gate={"n": 15, "k": 0, "u": 0, "pl": 0, "complete": True}))
    result = evidence["promotion_monitors"]["R1_gate"]
    assert (result["verdict"], result["reason"]) == ("UNKNOWN", "inconclusive")
    assert decision == "NoDecision"


def test_among_requirement_without_a_realization_has_no_binding():
    doc = among_module()
    req(doc, "R1")["blocks_promotion"] = False
    doc["realizations"] = [z for z in doc["realizations"] if z["requirement"] != "R1"]
    assert [i["code"] for i in readiness(doc, outcomes(R1_gate={"n": 5000, "k": 0, "u": 0, "pl": 0, "complete": True}))] == []


def test_aggregate_requirement_has_no_count_binding():
    doc = module()
    assert readiness(doc, outcomes(R6_gate={"n": 7, "sum": "0.3", "complete": True})) == []
    assert readiness(doc, outcomes(R6_gate={"n": 4000, "sum": "0.3", "complete": True})) == []


def test_binding_applies_to_the_candidate_only_and_to_1_8_only():
    doc = module()
    _, incumbent_issues = prepare_measurement_bundle(
        doc, named(doc, bundle(outcomes(R1_gate={"n": 3, "k": 0, "u": 0, "pl": 0, "complete": True}))), role="incumbent"
    )
    assert incumbent_issues == []
    old = safe_load((ROOT / "spec/examples/runtime-1.3/14-release-gate-on-eval-set.tvl.yml").read_text())
    names = [m["name"] for m in old["monitors"] if m.get("phase") == "promotion"]
    counts = {name: {"n": 3, "k": 0, "u": 0, "pl": 0, "complete": True} for name in names}
    assert readiness(old, counts) == []


def test_stale_realization_is_not_bound():
    doc = module()
    real(doc, "R1")["status"] = "stale"
    req(doc, "R1")["blocks_promotion"] = False
    assert readiness(doc, outcomes(R1_gate={"n": 7, "k": 0, "u": 0, "pl": 0, "complete": True})) == []


# --- minimum unreachable --------------------------------------------------------------------


def test_n_28_at_limit_0_10_and_confidence_0_95_can_never_be_met():
    doc = module()
    requirement, monitor = req(doc, "R1"), mon(doc, "R1_gate")
    seen = set()
    for k in range(0, 29):
        result = evaluate_promotion_monitor(requirement, monitor, {"n": 28, "k": k, "u": 0, "pl": 0, "complete": True})
        assert result["verdict"] != "MET", k
        seen.add(result["verdict"])
    assert evaluate_promotion_monitor(requirement, monitor, {"n": 28, "k": 0, "u": 0, "pl": 0, "complete": True})["reason"] == "inconclusive"
    assert evaluate_promotion_monitor(requirement, monitor, {"n": 29, "k": 0, "u": 0, "pl": 0, "complete": True})["verdict"] == "MET"
    assert "BREACHED" in seen


def test_n_28_never_promotes_through_the_gate():
    doc = module()
    real(doc, "R1")["examples"]["holdout"] = 28
    doc["evaluation_set"]["holdout"]["examples"] = 40
    decision, _ = gate(doc, outcomes(R1_gate={"n": 28, "k": 0, "u": 0, "pl": 0, "complete": True}))
    assert decision == "NoDecision"


# --- 5. an unrealized blocking requirement does not validate ---------------------------------


def run_gate_cli(doc_path: Path, tmp_path: Path, candidate_outcomes: Dict[str, Any]) -> subprocess.CompletedProcess:
    config, incumbent, candidate = write_inputs(safe_load(doc_path.read_text()), tmp_path, INCUMBENT, bundle(candidate_outcomes))
    return subprocess.run(
        [sys.executable, "-m", "tvl_tools.tvl_ci_gate.cli", str(doc_path), str(incumbent), str(candidate), "--config", str(config)],
        capture_output=True, text=True, cwd=ROOT, check=False,
    )


def test_ci_gate_refuses_a_module_with_too_few_holdout_examples_with_the_lint_code(tmp_path):
    result = run_gate_cli(SHORT, tmp_path, GOOD_OUTCOMES)
    assert result.returncode == 2
    report = json.loads(result.stdout)
    assert report["ok"] is False and "Decision" not in result.stdout
    assert {i["code"] for i in report["issues"] if i["severity"] == "error"} == {"realization_too_few_examples"}


def test_ci_gate_refuses_a_module_with_no_realization_with_the_lint_code(tmp_path):
    doc = module()
    doc["realizations"] = [z for z in doc["realizations"] if z["requirement"] != "R4"]
    path = tmp_path / "module.tvl.yml"
    path.write_text(json.dumps(doc))
    result = run_gate_cli(path, tmp_path, GOOD_OUTCOMES)
    assert result.returncode == 2
    report = json.loads(result.stdout)
    assert "requirement_not_realized" in {i["code"] for i in report["issues"]}
    assert "decision" not in report


def _table_row(stdout: str, monitor: str) -> List[str]:
    return next(line.split() for line in stdout.splitlines() if line.split()[1:2] == [monitor])


def test_ci_gate_evaluates_when_the_same_gap_is_non_blocking(tmp_path):
    doc = module()
    real(doc, "R1")["examples"]["holdout"] = 14  # below the minimum of 29: not realized, so not bound
    req(doc, "R1")["blocks_promotion"] = False
    path = tmp_path / "module.tvl.yml"
    path.write_text(json.dumps(doc))
    result = run_gate_cli(path, tmp_path, outcomes(R1_gate={"n": 14, "k": 0, "u": 0, "pl": 0, "complete": True}))
    assert result.returncode == 0, result.stdout
    assert "realization_too_few_examples" in result.stdout  # reported as info
    assert "Decision: Promote" in result.stdout
    assert "Non-blocking monitors not met" not in result.stdout
    assert _table_row(result.stdout, "R1_gate")[:6] == ["R1", "R1_gate", "false", "14", "0", "10.0%"]
    assert _table_row(result.stdout, "R1_gate")[-1] == "design_too_small"


def test_ci_gate_text_reports_a_non_blocking_breach(tmp_path):
    doc = module()
    req(doc, "R1")["blocks_promotion"] = False
    path = tmp_path / "module.tvl.yml"
    path.write_text(json.dumps(doc))
    result = run_gate_cli(path, tmp_path, outcomes(R1_gate={"n": 29, "k": 10, "u": 0, "pl": 0, "complete": True}))
    assert result.returncode == 0, result.stdout
    assert "Decision: Promote" in result.stdout
    assert "Non-blocking monitors not met" not in result.stdout
    row = _table_row(result.stdout, "R1_gate")
    assert row[:5] == ["R1", "R1_gate", "false", "29", "10"] and row[-1] == "not_met"


# --- the 1.8 twin of example 14 -------------------------------------------------------------


def test_twin_of_example_14_is_realized_and_valid():
    doc = safe_load(TWIN.read_text())
    assert doc["tvl_version"] == "1.8"
    assert [i for i in lint_module(doc) if i["severity"] == "error"] == []
    old = safe_load((ROOT / "spec/examples/runtime-1.3/14-release-gate-on-eval-set.tvl.yml").read_text())
    assert [r["name"] for r in doc["requirements"]] == [r["name"] for r in old["requirements"]]
    for r_new, r_old in zip(doc["requirements"], old["requirements"]):
        assert r_new == r_old
    result = subprocess.run(
        [sys.executable, "-m", "tvl_tools.tvl_lint.cli", "--realizations", str(TWIN)],
        capture_output=True, text=True, cwd=ROOT, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "not_realized" not in result.stdout and "too_few_examples" not in result.stdout


def test_malformed_aggregate_sum_reaches_the_gate_as_precision_limit():
    # RFC 0013 2.2(2): the bundle passes schema validation; the evaluator answers UNKNOWN, not a conversion error.
    doc = module()
    malformed = outcomes(R6_gate={"n": 1, "sum": "1e3", "complete": True})
    decision, evidence = gate(doc, malformed)
    assert decision == "NoDecision"
    assert evidence["promotion_monitors"]["R6_gate"]["reason"] == "aggregate_precision_limit"
    # a non-string sum is still a schema error
    assert list(measurement_validator().iter_errors(bundle(outcomes(R6_gate={"n": 1, "sum": 1000, "complete": True}))))
    # the old {n, k, complete} shape is unchanged and does not match the new branch
    v = measurement_validator()
    base = {"objective_values": CANDIDATE_QUALITY}
    assert not list(v.iter_errors({**base, "monitor_outcomes": {"R1_gate": {"n": 29, "k": 0, "u": 0, "pl": 0, "complete": True}}}))
    assert list(v.iter_errors({**base, "monitor_outcomes": {"R1_gate": {"n": 29, "k": "0", "complete": True}}}))
    assert list(v.iter_errors({**base, "monitor_outcomes": {"R6_gate": {"n": 1, "sum": "1", "k": 0, "complete": True}}}))


def test_a_1_9_module_keeps_the_holdout_count_binding():
    """RFC 0015 2.9: every rule keyed to 1.8 holds for 1.9."""
    doc = module()
    doc["tvl_version"] = "1.9"
    issues = readiness(doc, outcomes(R1_gate={"n": 28, "k": 0, "u": 0, "pl": 0, "complete": True}))
    assert [i["code"] for i in issues] == ["realization_count_mismatch"]
