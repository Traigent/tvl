"""RFC 0015: the gate judges the whole contract. One test per review finding, through the command line.

Each test fails on the gate before RFC 0015 (the replay in the finding promoted, ignored the input
or printed a false number) and states the behaviour now. The numbered cases P01 to P40 of the RFC
are conformance files (conformance/cases/promotion-gate), run by tests/test_conformance_suite.py."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest
import yaml


from tvl.configuration import config_digest
from tests.gate_inputs import schema_error
from tvl.promotion import epsilon_pareto_gate
from tvl_tools.tvl_ci_gate import cli

ROOT = Path(__file__).resolve().parents[1]
MODULE = yaml.safe_load((ROOT / "spec/examples/rag-support-bot.tvl.yml").read_text())
INCUMBENT = yaml.safe_load((ROOT / "spec/measurements/rag-support-bot.incumbent.measure.yml").read_text())
CANDIDATE = yaml.safe_load((ROOT / "spec/measurements/rag-support-bot.candidate.measure.yml").read_text())
CONFIG = yaml.safe_load((ROOT / "spec/configurations/rag-support-bot.config.yml").read_text())


def gate(tmp_path, monkeypatch, capsys, *, module=None, inc=None, cand=None, config=None, extra=()):
    """Run tvl-ci-gate on written files; return (exit code, parsed json)."""
    module = module or MODULE
    docs = {"module": module, "incumbent": inc or INCUMBENT, "candidate": cand or CANDIDATE, "config": config or CONFIG}
    paths = {}
    for name, doc in docs.items():
        paths[name] = tmp_path / f"{name}.yml"
        paths[name].write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    argv = ["tvl-ci-gate", str(paths["module"]), str(paths["incumbent"]), str(paths["candidate"]),
            "--config", str(paths["config"]), "--json", *extra]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as exc:
        cli.main()
    out = capsys.readouterr().out
    return exc.value.code, json.loads(out) if out.strip().startswith("{") else out


def test_the_shipped_examples_promote(tmp_path, monkeypatch, capsys):
    code, report = gate(tmp_path, monkeypatch, capsys)
    assert code == 0 and report["decision"] == "Promote", report


# F-025: the gate promoted without checking the candidate's settings.
def test_f025_a_candidate_configuration_outside_the_modules_domains_is_refused(tmp_path, monkeypatch, capsys):
    config = copy.deepcopy(CONFIG)
    first = next(iter(config["assignments"]))
    config["assignments"][first] = "not-a-value-of-the-domain"
    code, report = gate(tmp_path, monkeypatch, capsys, config=config)
    assert code == 2 and report["code"] == "invalid_configuration" and "decision" not in report


def test_f025_a_stale_config_digest_is_refused(tmp_path, monkeypatch, capsys):
    cand = copy.deepcopy(CANDIDATE)
    cand["evaluation"]["config_digest"] = "0" * 64
    code, report = gate(tmp_path, monkeypatch, capsys, cand=cand)
    assert code == 2 and report["code"] == "invalid_configuration"
    assert {i["code"] for i in report["issues"]} == {"config_digest_mismatch"}


def test_f025_a_missing_config_digest_is_refused(tmp_path, monkeypatch, capsys):
    cand = copy.deepcopy(CANDIDATE)
    del cand["evaluation"]["config_digest"]
    code, report = gate(tmp_path, monkeypatch, capsys, cand=cand)
    assert code == 2 and {i["code"] for i in report["issues"]} == {"config_digest_missing"}


def test_f025_config_is_required(tmp_path, monkeypatch, capsys):
    for name, doc in (("m", MODULE), ("i", INCUMBENT), ("c", CANDIDATE)):
        (tmp_path / f"{name}.yml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["tvl-ci-gate", *(str(tmp_path / f"{n}.yml") for n in "mic"), "--json"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2 and "decision" not in capsys.readouterr().out


# F-009: the gate could not tell which evaluation set or snapshot the evidence came from.
@pytest.mark.parametrize("role", ["incumbent", "candidate"])
@pytest.mark.parametrize("key", ["dataset", "snapshot_id"])
def test_f009_evidence_from_another_dataset_or_snapshot_is_refused(role, key, tmp_path, monkeypatch, capsys):
    bundles = {"incumbent": copy.deepcopy(INCUMBENT), "candidate": copy.deepcopy(CANDIDATE)}
    bundles[role]["evaluation"][key] = "some_other_eval_set"
    code, report = gate(tmp_path, monkeypatch, capsys, inc=bundles["incumbent"], cand=bundles["candidate"])
    assert code == 2 and report["code"] == "evidence_mismatch" and "decision" not in report
    assert f"{role}.evaluation.{key}" in {i["path"] for i in report["issues"]}


def test_f009_a_bundle_without_an_evaluation_block_is_refused(tmp_path, monkeypatch, capsys):
    inc = copy.deepcopy(INCUMBENT)
    del inc["evaluation"]
    code, report = gate(tmp_path, monkeypatch, capsys, inc=inc)
    assert code == 2 and report["code"] == "evidence_mismatch"


# F-032: extra p_value and delta turned a Reject into a Promote.
@pytest.mark.parametrize("key", ["p_value", "delta"])
def test_f032_precomputed_fields_in_an_objective_entry_are_a_schema_error(key, tmp_path, monkeypatch, capsys):
    cand = copy.deepcopy(CANDIDATE)
    cand["objective_values"]["quality"][key] = 0.0
    code, report = gate(tmp_path, monkeypatch, capsys, cand=cand)
    assert code == 2 and "decision" not in report
    assert any(i["path"].startswith("objective_values.quality") for i in report["issues"])


def test_f032_the_library_has_no_precomputed_path():
    spec = [{"name": "quality", "direction": "maximize"}]
    inc = {"objective_values": {"quality": {"mean": 0.5, "std": 0.1, "n": 50}}}
    cand = {"objective_values": {"quality": {"mean": 0.9, "std": 0.1, "n": 50, "p_value": 0.0, "delta": 1.0}}}
    with schema_error():
        epsilon_pareto_gate(inc, cand, {"alpha": 0.05, "min_effect": {"quality": 0.0}}, spec)


# F-034: a band objective passed on a claimed mean while its only sample was far outside.
def test_f034_samples_with_a_claimed_mean_are_two_forms(tmp_path, monkeypatch, capsys):
    module = copy.deepcopy(MODULE)
    module["objectives"].append({"name": "band_obj", "band": {"target": [90, 110], "alpha": 0.05}})
    module["promotion_policy"]["min_effect"]["band_obj"] = 0.0
    inc, cand = copy.deepcopy(INCUMBENT), copy.deepcopy(CANDIDATE)
    inc["objective_values"]["band_obj"] = {"mean": 100, "std": 2, "n": 50}
    cand["objective_values"]["band_obj"] = {"samples": [500], "mean": 100, "n": 50}
    code, report = gate(tmp_path, monkeypatch, capsys, module=module, inc=inc, cand=cand)
    assert code == 2 and report.get("decision") != "Promote"


# F-021: samples on one side and summary statistics on the other were silently dropped.
def test_f021_mixed_forms_are_refused_not_summarised_as_zero(tmp_path, monkeypatch, capsys):
    cand = copy.deepcopy(CANDIDATE)
    cand["objective_values"]["quality"] = {"samples": [0.8, 0.82, 0.84, 0.86]}
    code, report = gate(tmp_path, monkeypatch, capsys, cand=cand)
    assert code == 2 and "decision" not in report
    assert "mixed_evidence_form" in {i["code"] for i in report["readiness_issues"]}


def test_paired_needs_equal_length_samples_on_both_arms(tmp_path, monkeypatch, capsys):
    inc, cand = copy.deepcopy(INCUMBENT), copy.deepcopy(CANDIDATE)
    inc["objective_values"]["quality"] = {"samples": [0.5, 0.6, 0.55], "paired": True}
    cand["objective_values"]["quality"] = {"samples": [0.9, 0.91], "paired": True}
    code, report = gate(tmp_path, monkeypatch, capsys, inc=inc, cand=cand)
    assert code == 2 and "paired_evidence_invalid" in {i["code"] for i in report["readiness_issues"]}


# F-028: --policy was accepted and ignored.
def test_f028_the_policy_flag_and_the_policy_only_form_are_gone(tmp_path, monkeypatch, capsys):
    for name, doc in (("m", MODULE), ("i", INCUMBENT), ("c", CANDIDATE)):
        (tmp_path / f"{name}.yml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    m, i, c = (str(tmp_path / f"{n}.yml") for n in "mic")
    for argv in (["tvl-ci-gate", i, c, "--policy", m, "--json"], ["tvl-ci-gate", m, i, c, "--policy", m, "--json"]):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2
        assert "decision" not in capsys.readouterr().out


# F-010: very small p-values were printed wrongly (the tail now comes from the survival function).
def test_f010_a_tiny_p_value_is_printed_from_the_tail_not_one_minus_the_cdf(tmp_path, monkeypatch, capsys):
    cand = copy.deepcopy(CANDIDATE)
    cand["objective_values"]["quality"] = {"mean": 0.99, "std": 0.001, "n": 5000}
    inc = copy.deepcopy(INCUMBENT)
    inc["objective_values"]["quality"] = {"mean": 0.5, "std": 0.001, "n": 5000}
    code, report = gate(tmp_path, monkeypatch, capsys, inc=inc, cand=cand)
    p = report["evidence"]["per_objective"]["quality"]["p_value_super"]
    assert 0.0 <= p < 1e-12
    assert report["evidence"]["per_objective"]["quality"]["p_value_inferior"] == 1.0


# F-022: a value exactly on a band edge passed through rounding.
@pytest.mark.parametrize("edge", [90, 110, 0.1 + 0.2, 0.3])
def test_f022_a_mean_exactly_on_a_band_edge_never_passes(edge):
    from tvl.promotion import ObjectiveSpec, _test_banded_objective

    lo, hi = (edge, edge + 20) if edge in (90, 0.3) else (edge - 20, edge)
    spec = ObjectiveSpec(name="b", direction="maximize", epsilon=0.0, band={"target": [lo, hi], "alpha": 0.05})
    for mean in (lo, hi):
        result = _test_banded_objective(spec, {"mean": mean, "std": 0.0, "n": 50}, 0.05)
        assert result.verdict != "in_band"


# F-007: the specification said both "rounded to 0.1 percentage point" and "never rounded".
def test_f007_the_spec_no_longer_says_limit_is_rounded():
    text = (ROOT / "spec/promotion-gate-io.md").read_text(encoding="utf-8")
    assert "rounded to 0.1 percentage point" not in text


def test_the_digest_in_the_examples_is_the_digest_of_the_configuration():
    assert CANDIDATE["evaluation"]["config_digest"] == config_digest(CONFIG)


def test_values_too_large_to_compare_never_promote_and_never_crash(tmp_path, monkeypatch, capsys):
    """A finite mean of 1e308 is a valid reading (RFC 0015 2.2, exact arithmetic): the gate no longer refuses it for its
    square, it decides on the exact difference, and an effect that no variance can measure is NoDecision, never Promote."""
    cand = copy.deepcopy(CANDIDATE)
    cand["objective_values"]["quality"]["mean"] = 1e308
    code, report = gate(tmp_path, monkeypatch, capsys, cand=cand)
    assert code == 2 and report["decision"] == "NoDecision"
    assert "Numerical result" not in json.dumps(report)


# Review of the gate commit: banded objectives, missing and contradictory counts, unknown names, no defaulted count.

BAND = [{"name": "length", "band": {"target": [95, 105], "alpha": 0.05}}]
IN_BAND = {"mean": 100, "std": 2, "n": 50}
SAMPLES = {"samples": [100, 101, 99, 100, 102, 98]}
POLICY = {"alpha": 0.05, "min_effect": {"quality": 0.0}, "adjust": "none"}
CHANCE_POLICY = {**POLICY, "chance_constraints": [{"name": "harm", "threshold": 0.05, "confidence": 0.95}]}
QUALITY = [{"name": "quality", "direction": "maximize"}]


def pair(inc, cand):
    """Bundles for a standard objective that clearly improves plus the given banded evidence."""
    return (
        {"objective_values": {"quality": {"mean": 0.80, "std": 0.02, "n": 400}, **inc}},
        {"objective_values": {"quality": {"mean": 0.90, "std": 0.02, "n": 400}, **cand}},
    )


BAND_MODULE = QUALITY + BAND


def test_a_banded_objective_in_two_forms_is_refused_in_the_library():
    with schema_error() as info:
        epsilon_pareto_gate(*pair({"length": SAMPLES}, {"length": IN_BAND}), POLICY, BAND_MODULE)
    assert "mixed_evidence_form" in str(info.value.issues)


def test_a_banded_objective_paired_with_unequal_samples_is_refused_in_the_library():
    with schema_error() as info:
        epsilon_pareto_gate(*pair({"length": SAMPLES}, {"length": {"samples": [100, 101], "paired": True}}), POLICY, BAND_MODULE)
    assert "paired_evidence_invalid" in str(info.value.issues)


def test_a_banded_objective_missing_from_the_incumbent_never_promotes():
    assert epsilon_pareto_gate(*pair({"length": IN_BAND}, {"length": IN_BAND}), POLICY, BAND_MODULE)[0] == "Promote"
    decision, _ = epsilon_pareto_gate(*pair({}, {"length": IN_BAND}), POLICY, BAND_MODULE)
    assert decision != "Promote"


def test_a_banded_objective_missing_from_the_candidate_never_promotes():
    decision, _ = epsilon_pareto_gate(*pair({"length": IN_BAND}, {}), POLICY, BAND_MODULE)
    assert decision != "Promote"


def test_a_chance_outcome_without_violations_is_refused_not_read_as_zero():
    inc, cand = pair({}, {})
    inc["chance_outcomes"] = {"harm": {"violations": 1, "trials": 100}}
    cand["chance_outcomes"] = {"harm": {"trials": 100}}
    with schema_error():
        epsilon_pareto_gate(inc, cand, CHANCE_POLICY, QUALITY)


@pytest.mark.parametrize("outcome", [{"violations": 101, "trials": 100}, {"violations": -1, "trials": 100},
                                     {"violations": 1.5, "trials": 100}, {"violations": True, "trials": 100}])
def test_contradictory_chance_counts_are_malformed_not_a_decision(outcome):
    with schema_error():
        epsilon_pareto_gate(
            {"objective_values": {"quality": {"mean": 0.8, "std": 0.05, "n": 50}}},
            {"objective_values": {"quality": {"mean": 0.9, "std": 0.05, "n": 50}}, "chance_outcomes": {"harm": outcome}},
            CHANCE_POLICY, QUALITY)


@pytest.mark.parametrize("section,entry", [
    ("objective_values", {"extra": {"mean": 1, "std": 1, "n": 5}}),
    ("chance_outcomes", {"other": {"violations": 0, "trials": 10}}),
])
def test_an_evidence_name_the_module_does_not_declare_is_refused_in_the_library(section, entry):
    cand = {"objective_values": {"quality": {"mean": 0.9, "std": 0.05, "n": 50}}}
    cand[section] = {**cand.get(section, {}), **entry}
    with schema_error() as info:
        epsilon_pareto_gate({"objective_values": {"quality": {"mean": 0.8, "std": 0.05, "n": 50}}}, cand, POLICY, QUALITY)
    assert "unknown_evidence_name" in str(info.value.issues)


def test_an_unknown_evidence_name_through_the_command_line(tmp_path, monkeypatch, capsys):
    cand = copy.deepcopy(CANDIDATE)
    cand["objective_values"]["extra_metric"] = {"mean": 1, "std": 1, "n": 5}
    cand["chance_outcomes"]["extra_rate"] = {"violations": 0, "trials": 10}
    code, report = gate(tmp_path, monkeypatch, capsys, cand=cand)
    assert code == 2 and "decision" not in report
    paths = {i.get("path") for i in report["readiness_issues"] if i["code"] == "unknown_evidence_name"}
    assert {"objective_values.extra_metric", "chance_outcomes.extra_rate"} <= paths


def test_chance_counts_contradiction_through_the_command_line(tmp_path, monkeypatch, capsys):
    cand = copy.deepcopy(CANDIDATE)
    cand["chance_outcomes"]["latency_slo"] = {"violations": 300, "trials": 200}
    code, report = gate(tmp_path, monkeypatch, capsys, cand=cand)
    assert code == 2 and "decision" not in report
    assert "contradictory_counts" in {i["code"] for i in report["readiness_issues"]}


def test_chance_outcome_without_violations_through_the_command_line(tmp_path, monkeypatch, capsys):
    cand = copy.deepcopy(CANDIDATE)
    cand["chance_outcomes"]["latency_slo"] = {"trials": 200}
    code, report = gate(tmp_path, monkeypatch, capsys, cand=cand)
    assert code == 2 and "decision" not in report


# Monitor counts: n, k, u, pl are all stated; none is read as zero; k may not exceed n.

RUNTIME = yaml.safe_load((ROOT / "spec/examples/runtime-1.3/14-release-gate-on-eval-set.tvl.yml").read_text())


def monitor_case(kind):
    from tvl.promotion_monitor import evaluate_promotion_monitor
    mon = next(m for m in RUNTIME["monitors"] if next(r for r in RUNTIME["requirements"] if r["name"] == m["requirement"])["kind"] == kind)
    req = next(r for r in RUNTIME["requirements"] if r["name"] == mon["requirement"])
    return evaluate_promotion_monitor, req, mon


@pytest.mark.parametrize("missing", ["n", "k", "u", "pl"])
@pytest.mark.parametrize("kind", ["rate_bound", "zero_tolerance"])
def test_a_monitor_count_that_is_not_stated_is_refused_not_read_as_zero(kind, missing):
    from tvl.canonical import RuntimeClosedError
    evaluate, req, mon = monitor_case(kind)
    outcome = {"n": 500, "k": 0, "u": 0, "pl": 0, "complete": True}
    del outcome[missing]
    with pytest.raises(RuntimeClosedError):
        evaluate(req, mon, outcome)


def test_zero_tolerance_complete_is_stated_not_defaulted():
    from tvl.canonical import RuntimeClosedError
    evaluate, req, mon = monitor_case("zero_tolerance")
    with pytest.raises(RuntimeClosedError):
        evaluate(req, mon, {"n": 500, "k": 0, "u": 0, "pl": 0})


@pytest.mark.parametrize("outcome", [{"n": 5, "k": 6, "u": 0, "pl": 0}, {"n": 5, "k": 1, "u": -1, "pl": 0}, {"n": 5, "k": 1, "u": 0, "pl": 1.5}])
def test_contradictory_monitor_counts_are_refused_by_the_monitor(outcome):
    from tvl.canonical import RuntimeClosedError
    evaluate, req, mon = monitor_case("rate_bound")
    with pytest.raises(RuntimeClosedError):
        evaluate(req, mon, {**outcome, "complete": True})


@pytest.mark.parametrize("outcome", [{"n": 500, "k": 5}, {"n": 500, "k": 5, "u": 0}, {"n": 5, "k": 6, "u": 0, "pl": 0}])
def test_the_library_refuses_unusable_monitor_counts(outcome):
    inc = {"objective_values": {"quality": {"mean": 0.8, "std": 0.05, "n": 50}}}
    cand = {"objective_values": {"quality": {"mean": 0.9, "std": 0.05, "n": 50}}, "monitor_outcomes": {mon["name"]: outcome for mon in RUNTIME["monitors"] if mon.get("phase", "promotion") == "promotion"}}
    with schema_error():
        epsilon_pareto_gate(inc, cand, POLICY, QUALITY, requirements=RUNTIME["requirements"], monitors=RUNTIME["monitors"])


# Second review: both bundles are validated, an empty outcome is malformed, module_id is required everywhere.


def test_incumbent_chance_counts_are_validated_in_the_library():
    inc, cand = pair({}, {})
    inc["chance_outcomes"] = {"harm": {"violations": 11, "trials": 10}}
    cand["chance_outcomes"] = {"harm": {"violations": 0, "trials": 100}}
    with schema_error() as info:
        epsilon_pareto_gate(inc, cand, CHANCE_POLICY, QUALITY)
    assert "contradictory_counts" in str(info.value.issues)


def test_incumbent_monitor_counts_are_validated_in_the_library():
    inc = {"objective_values": {"quality": {"mean": 0.8, "std": 0.05, "n": 50}},
           "monitor_outcomes": {"grounded_answers_gate": {"n": 5, "k": 6, "u": 0, "pl": 0}}}
    cand = {"objective_values": {"quality": {"mean": 0.9, "std": 0.05, "n": 50}},
            "monitor_outcomes": {"grounded_answers_gate": {"n": 500, "k": 0, "u": 0, "pl": 0},
                                 "no_crm_delete_gate": {"n": 500, "k": 0, "u": 0, "pl": 0, "complete": True}}}
    with schema_error() as info:
        epsilon_pareto_gate(inc, cand, POLICY, QUALITY, requirements=RUNTIME["requirements"], monitors=RUNTIME["monitors"])
    assert "missing_monitor_counts" in str(info.value.issues)


def test_incumbent_chance_counts_are_validated_on_the_command_line(tmp_path, monkeypatch, capsys):
    inc = copy.deepcopy(INCUMBENT)
    inc["chance_outcomes"] = {"latency_slo": {"violations": 11, "trials": 10}}
    code, report = gate(tmp_path, monkeypatch, capsys, inc=inc)
    assert code == 2 and "decision" not in report
    assert "contradictory_counts" in {i["code"] for i in report["readiness_issues"]}


@pytest.mark.parametrize("who", ["incumbent", "candidate"])
def test_an_empty_chance_outcome_is_malformed_in_the_library(who):
    inc, cand = pair({}, {})
    inc["chance_outcomes"] = {"harm": {"violations": 0, "trials": 100}}
    cand["chance_outcomes"] = {"harm": {"violations": 0, "trials": 100}}
    {"incumbent": inc, "candidate": cand}[who]["chance_outcomes"]["harm"] = {}
    with schema_error() as info:
        epsilon_pareto_gate(inc, cand, CHANCE_POLICY, QUALITY)
    assert "contradictory_counts" in str(info.value.issues)


def test_zero_trials_is_still_the_error_decision():
    inc, cand = pair({}, {})
    cand["chance_outcomes"] = {"harm": {"violations": 0, "trials": 0}}
    assert epsilon_pareto_gate(inc, cand, CHANCE_POLICY, QUALITY)[0] == "Error"
    cand["chance_outcomes"] = {}
    assert epsilon_pareto_gate(inc, cand, CHANCE_POLICY, QUALITY)[0] == "Error"


def test_an_empty_chance_outcome_is_refused_on_the_command_line(tmp_path, monkeypatch, capsys):
    cand = copy.deepcopy(CANDIDATE)
    cand["chance_outcomes"]["latency_slo"] = {}
    code, report = gate(tmp_path, monkeypatch, capsys, cand=cand)
    assert code == 2 and "decision" not in report


@pytest.mark.parametrize("section", ["objective_values", "chance_outcomes", "monitor_outcomes"])
@pytest.mark.parametrize("value", [None, 0, "x", []])
def test_an_evidence_section_that_is_not_a_mapping_is_refused_not_a_crash(section, value):
    inc, cand = pair({}, {})
    cand[section] = value
    with schema_error() as info:
        epsilon_pareto_gate(inc, cand, POLICY, QUALITY)
    assert "malformed_evidence_section" in str(info.value.issues)


@pytest.mark.parametrize("role", ["incumbent", "candidate"])
@pytest.mark.parametrize("change", [None, "other.module"])
def test_a_bundle_without_the_modules_module_id_is_an_evidence_mismatch(role, change, tmp_path, monkeypatch, capsys):
    inc, cand = copy.deepcopy(INCUMBENT), copy.deepcopy(CANDIDATE)
    bundle = {"incumbent": inc, "candidate": cand}[role]
    if change is None:
        del bundle["module_id"]
    else:
        bundle["module_id"] = change
    code, report = gate(tmp_path, monkeypatch, capsys, inc=inc, cand=cand)
    assert code == 2 and "decision" not in report
    assert report["code"] == "evidence_mismatch"
    assert f"{role}.module_id" in {i.get("path") for i in report["issues"]}


@pytest.mark.parametrize("change", [None, "other.module"])
def test_a_configuration_without_the_modules_module_id_is_invalid(change, tmp_path, monkeypatch, capsys):
    config = copy.deepcopy(CONFIG)
    if change is None:
        del config["module_id"]
    else:
        config["module_id"] = change
    code, report = gate(tmp_path, monkeypatch, capsys, config=config)
    assert code == 2 and "decision" not in report
    assert report["code"] == "invalid_configuration"
    assert "module_mismatch" in {i["code"] for i in report["issues"]}
