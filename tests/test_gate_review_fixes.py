"""Decisions the promotion gate must get right on inputs where float arithmetic or loose text checks go wrong.

Each test states a rule (RFC 0015 2.2 to 2.4) and fails on the arithmetic or the check it replaces: an exact
margin is exactly zero, a variance is never squared in floating point, a trailing newline is not part of a
digest, one setting has one value. They run the library gate and the command line."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import math
import sys
from fractions import Fraction
from pathlib import Path

import pytest
import yaml

from tvl.configuration import (
    assignment_issues,
    candidate_validity_issues,
    config_digest,
    load_configuration,
    module_id_problem,
    validate_configuration,
)
from tvl.errors import ParseError, SchemaError
from tvl.gate_numerics import (
    exact,
    paired_moments,
    ratio_over_sqrt,
    sample_moments,
    sqrt_float,
    t_statistic,
)
from tvl.lints import lint_module
from tvl.measurement import _evaluate_objectives, _evaluate_promotion_readiness
from tvl.model import DuplicateAssignmentError, flatten_assignments
from tvl.promotion import (
    ObjectiveSpec,
    _test_banded_objective,
    chance_outcome_problem,
    epsilon_pareto_gate,
    evaluate_chance_constraint,
    monitor_outcome_problem,
)
from tvl.schema import validator
from tvl_tools.tvl_ci_gate import cli
from tvl_tools.tvl_config_validate import cli as config_cli

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "conformance/cases/promotion-gate/base"


def load(name):
    return yaml.safe_load((BASE / name).read_text(encoding="utf-8"))


MODULE, INCUMBENT, CANDIDATE, CONFIG = (
    load(n) for n in ("module.tvl.yml", "incumbent.bundle.yml", "candidate.bundle.yml", "candidate.config.yml")
)


def run_gate(tmp_path, module=MODULE, incumbent=INCUMBENT, candidate=CANDIDATE, config=CONFIG, digest=True):
    """The command line on the four documents (a ``str`` is written as it is); the JSON output and the exit code."""
    candidate = copy.deepcopy(candidate)
    if digest and isinstance(config, dict):
        candidate["evaluation"]["config_digest"] = config_digest(config)
    paths = []
    for key, doc in zip("micg", (module, incumbent, candidate, config)):
        path = tmp_path / f"{key}.yml"
        path.write_text(doc if isinstance(doc, str) else yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
        paths.append(str(path))
    argv, out, code = sys.argv, io.StringIO(), 0
    sys.argv = ["tvl-ci-gate", paths[0], paths[1], paths[2], "--config", paths[3], "--json"]
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                cli.main()
            except SystemExit as exc:
                code = exc.code or 0
    finally:
        sys.argv = argv
    return json.loads(out.getvalue()), code


def library(incumbent, candidate, module=MODULE):
    return epsilon_pareto_gate(
        incumbent, candidate, module["promotion_policy"], module["objectives"],
        requirements=module.get("requirements"), monitors=module.get("monitors"),
    )


def with_objectives(*arms, epsilon=0.01, name="accuracy"):
    module = copy.deepcopy(MODULE)
    module["promotion_policy"]["min_effect"][name] = epsilon
    inc, cand = copy.deepcopy(INCUMBENT), copy.deepcopy(CANDIDATE)
    inc["objective_values"][name], cand["objective_values"][name] = arms
    return module, inc, cand


# --- 1: module_id is compared directly, in one function ---------------------------------------


@pytest.mark.parametrize("declared", ["", " ", "\t", "demo.gate\n", " demo.gate", "other.module", 5, True, ["demo.gate"], None])
def test_module_id_that_is_not_the_modules_is_refused_everywhere(declared, tmp_path):
    assert module_id_problem(MODULE, declared) is not None
    config = {**CONFIG, "module_id": declared}
    report = validate_configuration(MODULE, config)
    assert not report["ok"] and any(i["code"] == "module_mismatch" for i in report["domains"])
    assert any(i["code"] == "module_mismatch" for i in candidate_validity_issues(MODULE, config))
    out, code = run_gate(tmp_path, config=config, digest=False)
    assert code == 2 and "decision" not in out
    # the command that validates a configuration gives the same answer as the gate
    path = tmp_path / "config.yml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    (tmp_path / "module.yml").write_text(yaml.safe_dump(MODULE), encoding="utf-8")
    sys.argv, stdout = ["tvl-config-validate", str(tmp_path / "module.yml"), str(path), "--json"], io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()), pytest.raises(SystemExit) as exit_info:
        config_cli.main()
    assert exit_info.value.code != 0


def test_the_modules_own_id_is_accepted():
    assert module_id_problem(MODULE, "demo.gate") is None
    assert validate_configuration(MODULE, CONFIG)["ok"]


def test_the_schemas_require_a_nonempty_module_id():
    for name, doc in (("tvl-configuration.schema.json", {"assignments": {}, "module_id": ""}),
                      ("tvl-measurement.schema.json", {"objective_values": {}, "module_id": ""})):
        assert list(validator(name).iter_errors(doc))


# --- 2: two assignments that flatten to one path ----------------------------------------------


def nested_module():
    module = copy.deepcopy(MODULE)
    module["tvars"][1]["name"] = "tuning.retries"
    module["constraints"]["structural"] = [{"expr": "model = large => tuning.retries <= 2"}]
    return module


ORDERS = {
    "flat then nested": {"model": "large", "tuning.retries": 3, "tuning": {"retries": 2}},
    "nested then flat": {"model": "large", "tuning": {"retries": 2}, "tuning.retries": 3},
}


@pytest.mark.parametrize("order", sorted(ORDERS))
def test_duplicate_flattened_path_is_refused_in_both_orders(order, tmp_path):
    assignments = ORDERS[order]
    with pytest.raises(DuplicateAssignmentError):
        flatten_assignments(assignments)
    assert [i["code"] for i in assignment_issues(assignments)] == ["duplicate_assignment_path"]
    config = {**CONFIG, "assignments": assignments}
    module = nested_module()
    report = validate_configuration(module, config)
    assert not report["ok"] and report["domains"][0]["code"] == "duplicate_assignment_path"
    assert any(i["code"] == "duplicate_assignment_path" for i in candidate_validity_issues(module, config))
    path = tmp_path / "bad.yml"
    path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    with pytest.raises(SchemaError) as info:
        load_configuration(path)
    assert info.value.code == "duplicate_assignment_path"
    candidate = copy.deepcopy(CANDIDATE)
    out, code = run_gate(tmp_path, module=module, candidate=candidate, config=config, digest=False)
    assert code == 2 and "decision" not in out
    assert any(i.get("code") == "duplicate_assignment_path" for i in out["issues"])


def test_one_order_never_promotes_while_the_reverse_fails(tmp_path):
    outcomes = set()
    for assignments in ORDERS.values():
        config = {**CONFIG, "assignments": assignments}
        out, code = run_gate(tmp_path, module=nested_module(), config=config)
        outcomes.add((out.get("decision"), code))
    assert outcomes == {(None, 2)}


def test_a_nested_assignment_alone_is_still_accepted(tmp_path):
    config = {**CONFIG, "assignments": {"model": "small", "tuning": {"retries": 3}}}
    out, code = run_gate(tmp_path, module=nested_module(), config=config)
    assert (out["decision"], code) == ("Promote", 0)


def test_context_symbols_that_flatten_to_one_path_have_no_value():
    from tvl.operational import _flatten_prefixed_symbols

    for context in ({"a.b": 1, "a": {"b": 2}}, {"a": {"b": 2}, "a.b": 1}):
        table: dict = {}
        _flatten_prefixed_symbols("env.context", context, table)
        assert "env.context.a.b" not in table


def test_legacy_declarations_that_flatten_to_one_path_are_refused():
    from tvl.model import InvalidDomainError, extract_domains

    leaf = {"type": "bool"}
    for tvars in ({"a.b": leaf, "a": {"b": leaf}}, {"a": {"b": leaf}, "a.b": leaf}):
        with pytest.raises(InvalidDomainError):
            extract_domains(tvars)


# --- 3: two settings must not share a digest -------------------------------------------------

FLOAT_MODULE_TEXT = (BASE / "module.tvl.yml").read_text(encoding="utf-8").replace(
    "constraints:",
    "  - name: x\n    type: float\n    domain: { range: [0.1, 0.100000000000000001], resolution: 1.0e-18 }\nconstraints:",
    1,
)
FLOAT_CONFIG_TEXT = (BASE / "candidate.config.yml").read_text(encoding="utf-8").rstrip() + "\n  x: {x}\n"


@pytest.mark.parametrize("text", ["0.100000000000000001", "0.30000000000000004000001", ".inf", ".nan"])
def test_a_number_whose_json_form_is_another_number_is_refused(text, tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(FLOAT_CONFIG_TEXT.format(x=text), encoding="utf-8")
    with pytest.raises(SchemaError) as info:
        load_configuration(path)
    assert info.value.code == "assignment_number_inexact"
    out, code = run_gate(tmp_path, module=FLOAT_MODULE_TEXT, config=FLOAT_CONFIG_TEXT.format(x=text), digest=False)
    assert code == 2 and "decision" not in out


@pytest.mark.parametrize("text", ["0.1", "1e-3", "1.50", "0.5", "100", "1.0e2", "0.10", "-2.5e-10"])
def test_ordinary_numbers_are_accepted(text, tmp_path):
    path = tmp_path / "config.yml"
    path.write_text(FLOAT_CONFIG_TEXT.format(x=text), encoding="utf-8")
    config = load_configuration(path)
    assert assignment_issues(config["assignments"]) == []
    assert config_digest(config) is not None


def test_inexact_assignments_have_no_digest_and_are_a_library_issue():
    from tvl.yaml_safe import safe_load

    config = safe_load("module_id: demo.gate\nassignments: {model: small, retries: 3, x: 0.100000000000000001}\n")
    assert config_digest(config) is None
    report = validate_configuration(MODULE, config)
    assert any(i["code"] == "assignment_number_inexact" for i in report["domains"])


# --- 4: the chance constraint passes its confidence as it is ----------------------------------


@pytest.mark.parametrize("confidence", [1e-17, 1e-300, 1e-9, 0.5, 0.95, 0.999999999])
def test_chance_upper_bound_uses_the_confidence_itself(confidence):
    from scipy import stats

    result = evaluate_chance_constraint("harm", {"violations": 0, "trials": 1}, 0.0, confidence)
    assert result.ci_upper == stats.beta.ppf(confidence, 1, 1) and result.ci_upper > 0
    assert result.verdict == "fail"


def test_a_tiny_confidence_never_turns_a_failed_chance_check_into_a_pass():
    module = copy.deepcopy(MODULE)
    module["promotion_policy"]["chance_constraints"] = [{"name": "harm", "threshold": 0, "confidence": 1e-17}]
    inc, cand = copy.deepcopy(INCUMBENT), copy.deepcopy(CANDIDATE)
    inc["chance_outcomes"] = {"harm": {"violations": 0, "trials": 100}}
    cand["chance_outcomes"] = {"harm": {"violations": 0, "trials": 1}}
    assert library(inc, cand, module)[0] == "Reject"


# --- 5: margins are formed exactly -------------------------------------------------------------


def test_welch_exactly_at_the_superiority_margin_does_not_promote(tmp_path):
    arm = lambda mean: {"mean": mean, "std": 1e-14, "n": 10**8}  # noqa: E731
    module, inc, cand = with_objectives(arm(0.1), arm(0.4), epsilon=0.3)
    decision, evidence = library(inc, cand, module)
    assert decision != "Promote" and evidence["per_objective"]["accuracy"]["p_value_super"] == 0.5
    out, code = run_gate(tmp_path, module=module, incumbent=inc, candidate=cand)
    assert out["decision"] != "Promote" and code == 2


def test_samples_exactly_at_the_margin_do_not_promote():
    inc = {"samples": [0.1, 0.1000001, 0.0999999, 0.1]}
    cand = {"samples": [0.4, 0.4000001, 0.3999999, 0.4]}
    module, i, c = with_objectives(inc, cand, epsilon=0.3)
    _decision, evidence = library(i, c, module)
    assert evidence["per_objective"]["accuracy"]["p_value_super"] == pytest.approx(0.5, abs=1e-9)


def test_paired_margin_is_formed_from_exact_differences():
    inc = {"samples": [0.1, 0.2, 0.3, 0.4, 0.15]}
    cand = {"samples": [0.4, 0.5, 0.6, 0.7, 0.45], "paired": True}
    module, i, c = with_objectives(inc, cand, epsilon=0.3)
    decision, evidence = library(i, c, module)
    entry = evidence["per_objective"]["accuracy"]
    assert entry["test_type"] == "paired" and decision != "Promote"


# --- 6, 10: no squaring in floating point ------------------------------------------------------

BAND = {"target": [0, 1e-170], "test": "TOST", "alpha": 0.05}


def banded(arm_i, arm_c, band=BAND):
    module = copy.deepcopy(MODULE)
    module["objectives"].append({"name": "len", "band": band})
    inc, cand = copy.deepcopy(INCUMBENT), copy.deepcopy(CANDIDATE)
    inc["objective_values"]["len"], cand["objective_values"]["len"] = arm_i, arm_c
    return module, inc, cand


def test_sampled_band_that_underflows_is_not_in_band():
    arm = {"samples": [0, 1e-170]}
    module, inc, cand = banded(arm, arm)
    decision, evidence = library(inc, cand, module)
    entry = evidence["per_objective"]["len"]
    assert decision != "Promote" and entry["verdict"] == "inconclusive"
    assert entry["p_value_lower"] == pytest.approx(0.25, rel=1e-6) and entry["p_value_upper"] == pytest.approx(0.25, rel=1e-6)


def test_finite_summary_whose_square_overflows_is_evidence():
    arm = {"mean": 5e159, "std": 1e155, "n": 50}
    module, inc, cand = banded(arm, arm, {"target": [0, 1e160], "test": "TOST", "alpha": 0.05})
    decision, evidence = library(inc, cand, module)
    assert evidence["per_objective"]["len"]["verdict"] == "in_band"


@pytest.mark.parametrize("std", [1e-200, 1e-160, 1e200, 1e308])
def test_extreme_standard_deviations_are_judged_not_refused(std):
    arm = {"mean": 0.5, "std": std, "n": 30}
    module, inc, cand = banded(arm, arm, {"target": [0, 1], "test": "TOST", "alpha": 0.05})
    decision, evidence = library(inc, cand, module)
    assert evidence["per_objective"]["len"]["verdict"] in {"in_band", "inconclusive"}


def test_numerics_do_not_underflow_or_overflow():
    mean, var = sample_moments([0, 1e-170])
    assert var == Fraction(exact(1e-170) ** 2, 2)
    assert sqrt_float(var) == pytest.approx(7.0710678118654755e-171, rel=1e-15)
    assert sqrt_float(Fraction(10) ** 700) == math.inf
    assert sqrt_float(Fraction(1, 10 ** 700)) == 0.0
    assert ratio_over_sqrt(Fraction(1), Fraction(10) ** -700) == math.inf
    assert t_statistic(Fraction(0), Fraction(0)) == 0.0 and t_statistic(Fraction(-1), Fraction(0)) == -math.inf
    assert paired_moments([0.3, 0.5], [0.1, 0.3]) == (Fraction(1, 5), Fraction(0))


# --- 7, 8: closed outcome shapes ---------------------------------------------------------------


def chance_module():
    module = copy.deepcopy(MODULE)
    module["promotion_policy"]["chance_constraints"] = [{"name": "harm", "threshold": 0.05, "confidence": 0.95}]
    return module


def chance_bundles(incumbent=None, candidate=None):
    inc, cand = copy.deepcopy(INCUMBENT), copy.deepcopy(CANDIDATE)
    if incumbent is not None:
        inc["chance_outcomes"] = {"harm": incumbent}
    cand["chance_outcomes"] = {"harm": candidate if candidate is not None else {"violations": 0, "trials": 500}}
    return inc, cand


def test_an_absent_incumbent_chance_outcome_is_accepted(tmp_path):
    module = chance_module()
    inc, cand = chance_bundles()
    assert library(inc, cand, module)[0] == "Promote"
    assert _evaluate_promotion_readiness(module, inc, role="incumbent") == []
    out, code = run_gate(tmp_path, module=module, incumbent=inc, candidate=cand)
    assert (out["decision"], code) == ("Promote", 0)


def test_an_absent_candidate_chance_outcome_is_not_ready():
    issues = _evaluate_promotion_readiness(chance_module(), copy.deepcopy(CANDIDATE), role="candidate")
    assert [i["code"] for i in issues] == ["missing_chance_counts"]


@pytest.mark.parametrize("outcome", [
    {"violations": 0, "trials": None}, {"violations": 0}, {"trials": 100}, {"violations": 0, "trials": 0},
    {"violations": 101, "trials": 100}, {"violations": 0, "trials": 100, "extra": 1}, {}, [], "x",
    {"violations": True, "trials": 100}, {"violations": 0.0, "trials": 100}, {"violations": -1, "trials": 100},
])
def test_a_supplied_incumbent_chance_outcome_is_validated(outcome, tmp_path):
    module = chance_module()
    inc, cand = chance_bundles(incumbent=outcome)
    with pytest.raises(SchemaError):
        library(inc, cand, module)
    assert chance_outcome_problem(outcome, "incumbent")
    if isinstance(outcome, dict):
        out, code = run_gate(tmp_path, module=module, incumbent=inc, candidate=cand)
        assert code == 2 and "decision" not in out


@pytest.mark.parametrize("outcome", [
    {"violations": 0, "trials": None}, {"violations": 0, "trials": 100, "extra": 1}, {"violations": 5, "trials": 4}, {},
])
def test_a_malformed_candidate_chance_outcome_is_refused(outcome):
    module = chance_module()
    inc, cand = chance_bundles(candidate=outcome)
    with pytest.raises(SchemaError):
        library(inc, cand, module)


@pytest.mark.parametrize("outcome", [{"violations": 0, "trials": 0}, {"violations": 0}])
def test_a_candidate_without_trials_keeps_the_error_decision(outcome):
    module = chance_module()
    inc, cand = chance_bundles(candidate=outcome)
    decision, evidence = library(inc, cand, module)
    assert decision == "Error" and evidence["chance_constraints"]["harm"]["code"] == "zero_trials"


@pytest.mark.parametrize("kind,outcome", [
    ("aggregate_bound", {"n": 40, "sum": "1.9", "complete": True, "u": 1}),
    ("aggregate_bound", {"n": 40, "sum": "1.9", "complete": True, "k": 0}),
    ("zero_tolerance", {"n": 5, "k": 0, "u": 0, "pl": 0, "complete": True, "extra": 1}),
    ("rate_bound", {"n": 5, "k": 0, "u": 0, "pl": 0, "sum": "1"}),
    ("rate_bound", {"n": 5, "k": 0, "u": 0, "pl": 0, "x": 1}),
])
def test_monitor_outcomes_have_one_closed_shape_per_kind(kind, outcome):
    assert monitor_outcome_problem(kind, outcome)


@pytest.mark.parametrize("kind,outcome", [
    ("aggregate_bound", {"n": 40, "sum": "1.9", "complete": True}),
    ("zero_tolerance", {"n": 5, "k": 0, "u": 0, "pl": 0, "complete": True}),
    ("rate_bound", {"n": 5, "k": 0, "u": 0, "pl": 0}),
    ("rate_bound", {"n": 5, "k": 0, "u": 0, "pl": 0, "complete": False}),
])
def test_well_formed_monitor_outcomes_are_accepted(kind, outcome):
    assert monitor_outcome_problem(kind, outcome) is None


# --- 11: the objective validator and the gate read a band alike --------------------------------


def test_a_mean_inside_a_centered_band_is_not_a_violation():
    module = {"objectives": [{"name": "a", "band": {"target": {"center": 0.8, "tol": 0.7}}}]}
    data = {"objective_values": {"a": {"mean": 0.1, "std": 0, "n": 2}}}
    assert _evaluate_objectives(module, data) == []
    outside = {"objective_values": {"a": {"mean": 0.09999, "std": 0, "n": 2}}}
    assert [i["code"] for i in _evaluate_objectives(module, outside)] == ["band_violation"]


@pytest.mark.parametrize("target,mean", [([0.2, 0.4], 0.4), ([0.2, 0.4], 0.2), ({"center": 0.2, "tol": 0.1}, 0.3), ({"center": 0.8, "tol": 0.7}, 1.5)])
def test_the_validator_and_the_gate_agree_on_the_band_edge(target, mean):
    module = {"objectives": [{"name": "a", "band": {"target": target, "alpha": 0.05}}]}
    entry = {"mean": mean, "std": 0, "n": 2}
    validator_says_out = bool(_evaluate_objectives(module, {"objective_values": {"a": entry}}))
    spec = ObjectiveSpec(name="a", direction="maximize", epsilon=0.0, band=module["objectives"][0]["band"])
    gate_says_out = _test_banded_objective(spec, entry, 0.05).verdict == "out_of_band"
    assert validator_says_out == gate_says_out


def test_the_slo_compares_the_decimal_mean():
    module = {"objectives": [{"name": "a", "direction": "maximize", "slo": {"threshold": 0.3}}]}
    data = {"objective_values": {"a": {"samples": [0.1, 0.2, 0.6, 0.0]}}}  # the mean is 0.225 as a decimal; below
    assert [i["code"] for i in _evaluate_objectives(module, data)] == ["slo_violation"]
    data = {"objective_values": {"a": {"samples": [0.1, 0.2, 0.3, 0.6]}}}  # 0.3 exactly
    assert _evaluate_objectives(module, data) == []


# --- 12: a band's alpha is above 0 and below 0.5 -----------------------------------------------


@pytest.mark.parametrize("alpha", [0, -0.1, 0.5, 0.75, 1, 1.5])
def test_band_alpha_outside_the_open_half_is_refused(alpha):
    module = copy.deepcopy(MODULE)
    module["objectives"].append({"name": "len", "band": {"target": [0, 1], "test": "TOST", "alpha": alpha}})
    assert any(i["code"] == "invalid_band_alpha" for i in lint_module(module))
    assert list(validator().iter_errors(module))
    module["promotion_policy"]["min_effect"]["len"] = 0
    inc, cand = copy.deepcopy(INCUMBENT), copy.deepcopy(CANDIDATE)
    arm = {"mean": 0, "std": 0, "n": 2}
    inc["objective_values"]["len"], cand["objective_values"]["len"] = arm, arm
    with pytest.raises(ParseError):
        library(inc, cand, module)


@pytest.mark.parametrize("alpha", [0.001, 0.05, 0.25, 0.4999])
def test_band_alpha_below_one_half_is_accepted(alpha):
    module = copy.deepcopy(MODULE)
    module["objectives"].append({"name": "len", "band": {"target": [0, 1], "test": "TOST", "alpha": alpha}})
    assert not any(i["code"] == "invalid_band_alpha" for i in lint_module(module))


def test_the_policy_alpha_is_the_band_alpha_when_the_band_gives_none():
    module = copy.deepcopy(MODULE)
    module["promotion_policy"]["alpha"] = 0.6
    module["objectives"].append({"name": "len", "band": {"target": [0, 1], "test": "TOST"}})
    inc, cand = copy.deepcopy(INCUMBENT), copy.deepcopy(CANDIDATE)
    arm = {"mean": 0.5, "std": 0.1, "n": 20}
    inc["objective_values"]["len"], cand["objective_values"]["len"] = arm, arm
    with pytest.raises(ParseError):
        library(inc, cand, module)


def test_a_mean_on_a_band_edge_is_inconclusive_at_every_accepted_alpha():
    for alpha in (0.05, 0.25, 0.4999):
        spec = ObjectiveSpec(name="a", direction="maximize", epsilon=0.0, band={"target": [0, 1], "alpha": alpha})
        assert _test_banded_objective(spec, {"mean": 0, "std": 0, "n": 2}, alpha).verdict == "inconclusive"


# --- 9: a trailing newline is not part of a pattern-checked string ------------------------------


def test_the_gate_refuses_a_digest_with_a_trailing_newline(tmp_path):
    for role in ("incumbent", "candidate"):
        inc, cand = copy.deepcopy(INCUMBENT), copy.deepcopy(CANDIDATE)
        target = inc if role == "incumbent" else cand
        target["evaluation"]["config_digest"] = "a" * 64 + "\n"
        out, code = run_gate(tmp_path, incumbent=inc, candidate=cand, digest=role == "incumbent")
        assert code == 2 and "decision" not in out
        assert any("evaluation.config_digest" in str(i.get("path")) for i in out["issues"])


# --- the report's monitor arithmetic decides near an edge exactly, too ----------------------------


def test_a_threshold_near_one_is_decided_exactly_within_the_approximation_error():
    """Near 1 the relative guard shrinks to the threshold's distance from 1, below the 1e-95 error of the 100-digit sums."""
    from decimal import Decimal, localcontext

    from tvl.requirement_verdict import _CTX, _cmp, _dec

    threshold = 1 - Fraction(1, 10 ** 70)
    exact_value = threshold - Fraction(1, 10 ** 120)  # below the threshold
    with localcontext(_CTX):
        approximate = _dec(threshold) + Decimal(3) * Decimal(10) ** -100  # a sum off by a few units in the last place
    assert _cmp(approximate, threshold, lambda: exact_value) == -1


def test_a_document_without_module_id_is_refused_even_when_the_module_has_none():
    from tvl.configuration import module_id_problem

    assert module_id_problem({}, None) == "missing"
    assert module_id_problem({"tvl": {"module": "a.b"}}, None) == "missing"
    assert module_id_problem({"tvl": {"module": "a.b"}}, "a.b") is None
    for declared in ("", " ", "a.b\n", 1, ["a.b"]):
        assert module_id_problem({"tvl": {"module": "a.b"}}, declared) == "differs"
