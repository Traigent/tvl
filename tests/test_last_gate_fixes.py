"""The last fix batch of the gate and the constraint language, one section per rule.

Each rule has a test that fails on the code before the fix and a test that the nearest legitimate input is
still accepted. The sections are named by the rule, not by a review number.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.test_gate_review_fixes import CANDIDATE, CONFIG, INCUMBENT, MODULE, library, run_gate
from tvl.configuration import candidate_validity_issues, config_digest, validate_configuration
from tvl.errors import SchemaError
from tvl.lints import lint_module
from tvl.loader import load
from tvl.model import InvalidDomainError
from tvl.measurement import prepare_measurement_bundle, validate_measurement
from tvl.operational import check_derived_preconditions, check_operational
from tvl.promotion import evaluate_chance_constraint
from tvl.schema import validator
from tvl.structural_parser import StructuralParseError
from tvl.structural_sat import check_structural
from tvl.yaml_safe import safe_load
from tvl_tools.tvl_check_operational import cli as operational_cli
from tvl_tools.tvl_check_structural import cli as structural_cli
from tvl_tools.tvl_config_validate import cli as config_cli
from tvl_tools.tvl_lint import cli as lint_cli
from tvl_tools.tvl_measure_validate import cli as measure_cli
from tvl_tools.tvl_validate import cli as validate_cli

ROOT = Path(__file__).resolve().parents[1]


def codes(issues: list[dict[str, Any]]) -> list[str]:
    return [issue["code"] for issue in issues]


def run_tool(main, argv: list[str], both: bool = False) -> tuple[int, str]:
    """A command's exit code and standard output (with ``both``, its standard error too)."""
    saved, out, code = sys.argv, io.StringIO(), 0
    sys.argv = argv
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out if both else io.StringIO()):
            try:
                main()
            except SystemExit as exc:
                code = exc.code or 0
    finally:
        sys.argv = saved
    return code, out.getvalue()


def write(tmp_path: Path, name: str, doc: Any) -> str:
    path = tmp_path / name
    path.write_text(doc if isinstance(doc, str) else yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return str(path)


def json_of(text: str) -> dict[str, Any]:
    """The last JSON object a command printed (some commands print an event line first)."""
    start = text.find("\n{\n")
    return json.loads(text[start + 1 :] if start >= 0 else text)


def with_digest(candidate: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(candidate)
    out["evaluation"]["config_digest"] = config_digest(config)
    return out


# --- environment.context gives each dotted path once --------------------------------------------------------


def ambiguous_module() -> dict[str, Any]:
    module = copy.deepcopy(MODULE)
    module["environment"]["context"] = {"a.b": 1, "a": {"b": 2}}
    return module


def test_duplicate_context_paths_are_refused_when_no_constraint_reads_them(tmp_path):
    module = ambiguous_module()
    out, code = run_gate(tmp_path, module=module)
    assert code == 2 and "decision" not in out  # refused at step 0, with the lint issue
    assert any(i["code"] == "duplicate_assignment_path" and i["path"] == ["environment", "context"] for i in out["issues"])
    assert "duplicate_assignment_path" in codes(lint_module(module))
    result = check_operational(module)
    assert not result.ok and "duplicate_assignment_path" in codes(result.issues)
    assert "duplicate_assignment_path" in codes(check_derived_preconditions(module))
    assert "duplicate_assignment_path" in codes(candidate_validity_issues(module, CONFIG))
    # the command that reports readiness refuses the same module, and so does the lint command
    code, text = run_tool(
        measure_cli.main,
        ["tvl-measure-validate", write(tmp_path, "m.yml", module), write(tmp_path, "c.yml", CONFIG),
         write(tmp_path, "b.yml", with_digest(CANDIDATE, CONFIG)), "--json"],
    )
    assert code == 2 and "duplicate_assignment_path" in text
    code, _ = run_tool(lint_cli.main, ["tvl-lint", write(tmp_path, "m2.yml", module)])
    assert code != 0


def test_nested_context_without_a_repeated_path_is_accepted(tmp_path):
    module = copy.deepcopy(MODULE)
    module["environment"]["context"] = {"a": {"b": 1}, "c.d": 2}
    out, code = run_gate(tmp_path, module=module)
    assert code == 0 and out["decision"] == "Promote"
    assert "duplicate_assignment_path" not in codes(lint_module(module))
    assert check_operational(module).ok


# --- the readiness command runs the gate's evidence-identity check -----------------------------------------


def measure(tmp_path, bundle, config=CONFIG, module=MODULE):
    code, text = run_tool(
        measure_cli.main,
        ["tvl-measure-validate", write(tmp_path, "m.yml", module), write(tmp_path, "c.yml", config),
         write(tmp_path, "b.yml", bundle), "--json"],
    )
    return code, json.loads(text)


def test_readiness_refuses_a_bundle_measured_on_another_dataset(tmp_path):
    bundle = with_digest(CANDIDATE, CONFIG)
    bundle["evaluation"]["dataset"] = "demo_tuning"
    code, report = measure(tmp_path, bundle)
    assert report["promotion_ready"] is False
    assert [(i["code"], i["path"]) for i in report["promotion_readiness"]] == [
        ("evidence_mismatch", "candidate.evaluation.dataset")
    ]
    out, gate_code = run_gate(tmp_path, candidate=bundle)  # the gate gives the same finding
    assert gate_code == 2 and out["issues"][0]["path"] == "candidate.evaluation.dataset"


def test_readiness_names_a_foreign_module_once_and_accepts_the_right_bundle(tmp_path):
    bundle = with_digest(CANDIDATE, CONFIG)
    bundle["module_id"] = "other.module"
    code, report = measure(tmp_path, bundle)
    assert [i["path"] for i in report["promotion_readiness"]] == ["candidate.module_id"]
    code, report = measure(tmp_path, with_digest(CANDIDATE, CONFIG))
    assert code == 0 and report["promotion_ready"] is True and report["promotion_readiness"] == []


# --- a configuration names its module, for the checker as for the gate ------------------------------------


def test_the_configuration_checker_requires_module_id(tmp_path):
    config = copy.deepcopy(CONFIG)
    del config["module_id"]
    report = validate_configuration(MODULE, config)
    assert not report["ok"] and "module_mismatch" in codes(report["domains"])
    code, text = run_tool(
        config_cli.main, ["tvl-config-validate", write(tmp_path, "m.yml", MODULE), write(tmp_path, "c.yml", config), "--json"]
    )
    assert code != 0 and "module_mismatch" in text
    code, text = run_tool(
        config_cli.main, ["tvl-config-validate", write(tmp_path, "m.yml", MODULE), write(tmp_path, "c2.yml", CONFIG), "--json"]
    )
    assert code == 0 and json_of(text)["status"] == "valid"


def test_an_empty_module_id_is_a_schema_error_on_the_command_line(tmp_path):
    config = {**CONFIG, "module_id": ""}
    code, text = run_tool(
        config_cli.main, ["tvl-config-validate", write(tmp_path, "m.yml", MODULE), write(tmp_path, "c.yml", config), "--json"]
    )
    assert code != 0 and "module_mismatch" not in text
    assert "module_mismatch" in codes(validate_configuration(MODULE, config)["domains"])  # the library has no schema step


# --- a plain scalar that is a number in the TVL grammar loads as a number ---------------------------------


@pytest.mark.parametrize("text,value", [("1e-3", 0.001), ("1E3", 1000.0), ("-2e+5", -200000.0), ("1.5e2", 150.0), ("0e0", 0.0)])
def test_a_plain_exponent_scalar_is_a_number(text, value):
    loaded = safe_load(f"x: {text}\ny: [{text}]\n")
    assert type(loaded["x"]) is float and loaded["x"] == value and loaded["y"] == [value]


@pytest.mark.parametrize("text", ["\"1e-3\"", "'1E3'", "1e", "e3", "+1e3", "1e3x", "1_0e2", "0x1e3", "1e-3-1", "1.e3"])
def test_a_quoted_or_malformed_scalar_stays_text(text):
    assert type(safe_load(f"x: {text}\n")["x"]) is not float or text in ("1.e3",)


def test_an_exponent_assignment_is_a_float_in_a_configuration_and_a_derived_constraint(tmp_path):
    module = copy.deepcopy(MODULE)
    module["tvars"].append({"name": "x", "type": "float", "domain": [0.001]})
    text = yaml.safe_dump({**CONFIG, "assignments": {**CONFIG["assignments"], "x": 0.001}}, sort_keys=False).replace(
        "x: 0.001", "x: 1e-3"
    )
    assert "x: 1e-3" in text
    code, out = run_tool(config_cli.main, ["tvl-config-validate", write(tmp_path, "m.yml", module), write(tmp_path, "c.yml", text), "--json"])
    assert code == 0 and json_of(out)["status"] == "valid"
    context = safe_load("x: 1e-3\n")
    derived = copy.deepcopy(MODULE)
    derived["environment"]["context"] = context
    derived["constraints"]["derived"] = [{"require": "env.context.x = 1e-3"}]
    assert check_operational(derived).ok


# --- the chance decision compares the exact binomial tail -------------------------------------------------


def test_a_bound_equal_to_the_threshold_passes():
    result = evaluate_chance_constraint("h", {"violations": 0, "trials": 2}, 0.3, 0.51)
    assert result.verdict == "pass" and result.ci_upper <= 0.3 and result.reason == ""


def test_a_bound_just_above_the_threshold_fails_and_the_text_agrees():
    result = evaluate_chance_constraint("h", {"violations": 0, "trials": 2}, 0.2999, 0.51)
    assert result.verdict == "fail" and result.ci_upper > 0.2999
    shown = result.reason.split("(")[1].split(")")[0]
    assert float(shown) > 0.2999  # the printed bound is above the printed threshold


def test_a_failing_bound_is_printed_above_a_threshold_it_is_closest_to():
    # 0 of 2 at confidence 0.51: the bound is exactly 0.3 (to 17 digits); a threshold one step below fails
    threshold = 0.29999999999999993
    result = evaluate_chance_constraint("h", {"violations": 0, "trials": 2}, threshold, 0.51)
    assert result.verdict == "fail" and result.ci_upper > threshold
    assert float(result.reason.split("(")[1].split(")")[0]) > threshold


def test_the_exact_tail_agrees_with_the_quantile_away_from_the_boundary():
    import random

    from scipy import stats

    rng = random.Random(7)
    for _ in range(400):
        trials = rng.randint(1, 200)
        violations = rng.randint(0, trials)
        threshold = round(rng.uniform(0, 1), 3)
        confidence = rng.choice([0.5, 0.8, 0.9, 0.95, 0.99])
        bound = 1.0 if violations == trials else stats.beta.ppf(confidence, violations + 1, trials - violations)
        if abs(bound - threshold) < 1e-9:
            continue
        result = evaluate_chance_constraint("h", {"violations": violations, "trials": trials}, threshold, confidence)
        assert (result.verdict == "pass") == (bound <= threshold), (violations, trials, threshold, confidence)


def test_a_large_trial_count_uses_the_quantile_and_never_passes_on_a_tie():
    assert evaluate_chance_constraint("h", {"violations": 0, "trials": 20000}, 0.01, 0.95).verdict == "pass"
    assert evaluate_chance_constraint("h", {"violations": 0, "trials": 20000}, 0.0001, 0.95).verdict == "fail"
    # the quantile of 0 in 20000 at 0.95 is within 1e-9 of this threshold: read as failing, never as passing
    from scipy import stats

    bound = float(stats.beta.ppf(0.95, 1, 20000))
    assert evaluate_chance_constraint("h", {"violations": 0, "trials": 20000}, bound, 0.95).verdict == "fail"


# --- a present null objective entry is malformed in the library -------------------------------------------


def test_a_null_objective_entry_is_refused_by_the_library():
    candidate = copy.deepcopy(CANDIDATE)
    candidate["objective_values"]["accuracy"] = None
    with pytest.raises(SchemaError) as info:
        library(INCUMBENT, candidate)
    assert info.value.issues[0]["code"] == "invalid_objective_entry"
    incumbent = copy.deepcopy(INCUMBENT)
    incumbent["objective_values"]["accuracy"] = None
    with pytest.raises(SchemaError):
        library(incumbent, CANDIDATE)


def test_an_absent_objective_entry_is_still_missing_evidence():
    candidate = copy.deepcopy(CANDIDATE)
    del candidate["objective_values"]["accuracy"]
    assert library(INCUMBENT, candidate)[0] == "NoDecision"


# --- an explicit null tvl_version is unknown, and the version is checked first ----------------------------


@pytest.mark.parametrize("declared", [None, "99.0", "", 1.95])
def test_every_entry_point_refuses_an_unknown_or_null_version_first(declared, tmp_path):
    module = copy.deepcopy(MODULE)
    module["tvl_version"] = declared
    assert codes(lint_module(module)) == ["unknown_tvl_version"]
    for call in (
        lambda: check_operational(module),
        lambda: check_derived_preconditions(module),
        lambda: check_structural(module),
        lambda: validate_configuration(module, CONFIG),
        lambda: candidate_validity_issues(module, CONFIG),
        lambda: validate_measurement(module, CONFIG, CANDIDATE),
        lambda: prepare_measurement_bundle(module, CANDIDATE),
    ):
        with pytest.raises(SchemaError) as info:
            call()
        assert info.value.code == "unknown_tvl_version"
    path = write(tmp_path, "m.yml", module)
    with pytest.raises(SchemaError) as info:
        load(path)
    assert info.value.code == "unknown_tvl_version"


def test_the_version_comes_before_the_pack_check_and_the_schema(tmp_path):
    pack = {"tvl_version": None, "pack": {"module": "acme.pack"}, "requirements": [], "monitors": []}
    with pytest.raises(SchemaError) as info:
        load(write(tmp_path, "p.yml", pack))
    assert info.value.code == "unknown_tvl_version"
    pack["tvl_version"] = "1.3"
    with pytest.raises(SchemaError) as info:
        load(write(tmp_path, "p2.yml", pack))
    assert info.value.code == "unsupported_construct"


def test_commands_report_the_version_first(tmp_path):
    module = copy.deepcopy(MODULE)
    module["tvl_version"] = None
    module["tvars"] = "not a list"  # any later finding would come after the version
    path = write(tmp_path, "m.yml", module)
    for main, argv in (
        (operational_cli.main, ["tvl-check-operational", path, "--json"]),
        (structural_cli.main, ["tvl-check-structural", path, "--json"]),
        (validate_cli.main, ["tvl-validate", path]),
    ):
        code, text = run_tool(main, argv, both=True)
        assert code != 0 and "unknown_tvl_version" in text, (argv[0], text)


def test_an_absent_and_a_known_version_are_still_accepted():
    module = copy.deepcopy(MODULE)
    del module["tvl_version"]
    assert "unknown_tvl_version" not in codes(lint_module(module))
    for declared in ("1.8", "1.9", 1.9):
        module["tvl_version"] = declared
        assert "unknown_tvl_version" not in codes(lint_module(module))
        assert check_operational(module).ok


# --- a band without its own alpha uses the policy's ---------------------------------------------------------


def banded(alpha: Any = None, policy_alpha: Any = 0.05) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    module = copy.deepcopy(MODULE)
    band: dict[str, Any] = {"target": [0, 1], "test": "TOST"}
    if alpha is not None:
        band["alpha"] = alpha
    module["objectives"].append({"name": "length", "band": band})
    module["promotion_policy"]["alpha"] = policy_alpha
    incumbent, candidate = copy.deepcopy(INCUMBENT), copy.deepcopy(CANDIDATE)
    incumbent["objective_values"]["length"] = {"mean": 0.5, "std": 0.05, "n": 50}
    candidate["objective_values"]["length"] = {"mean": 0.5, "std": 0.05, "n": 50}
    return module, incumbent, candidate


def test_a_band_without_alpha_inherits_the_policy_alpha(tmp_path):
    module, incumbent, candidate = banded()
    assert not list(validator("tvl.schema.json").iter_errors(module))
    assert "invalid_band_alpha" not in codes(lint_module(module))
    out, code = run_gate(tmp_path, module=module, incumbent=incumbent, candidate=candidate)
    assert code == 0 and out["decision"] == "Promote"
    assert out["evidence"]["per_objective"]["length"]["verdict"] == "in_band"


@pytest.mark.parametrize("policy_alpha", [0.5, 0.7, 0.99])
def test_the_inherited_alpha_must_be_below_one_half(policy_alpha, tmp_path):
    module, incumbent, candidate = banded(policy_alpha=policy_alpha)
    issues = [i for i in lint_module(module) if i["code"] == "invalid_band_alpha"]
    assert len(issues) == 1 and issues[0]["path"] == ["objectives", 1, "band"]
    out, code = run_gate(tmp_path, module=module, incumbent=incumbent, candidate=candidate)
    assert code == 2 and "decision" not in out


def test_an_own_alpha_is_still_checked_and_wins_over_the_policy(tmp_path):
    module, _, _ = banded(alpha=0.7)
    assert [i["path"] for i in lint_module(module) if i["code"] == "invalid_band_alpha"] == [["objectives", 1, "band", "alpha"]]
    module, incumbent, candidate = banded(alpha=0.1, policy_alpha=0.7)
    assert "invalid_band_alpha" not in codes(lint_module(module))
    out, code = run_gate(tmp_path, module=module, incumbent=incumbent, candidate=candidate)
    assert code == 0


@pytest.mark.parametrize(
    "path", ["spec/grammar/tvl.schema.json", "vscode-tvl/schemas/tvl.schema.json", "editor_shared/vscode/schemas/tvl.schema.json"]
)
def test_no_schema_copy_requires_a_band_alpha(path):
    text = (ROOT / path).read_text(encoding="utf-8")
    assert '"required": ["target", "test", "alpha"]' not in text and '"required": ["target", "test"]' in text


# --- the proof README states the theorem's hypotheses --------------------------------------------------------


def test_the_proof_readme_names_every_hypothesis_of_the_smt_theorems():
    text = (ROOT / "proofs/README.md").read_text(encoding="utf-8")
    status = text[text.index("`TVL.SMTEncoding`") : text.index("`TVL.SMTWitness`")]
    for name in ("ModelDefinedOn", "FormulaNumericInvariant", "well formed", "DomainRoundtrip", "ModelInDomainOn"):
        assert name in status, name


# --- messages never repeat a submitted value or a whole formula -------------------------------------------


def test_a_count_mismatch_message_does_not_repeat_the_submitted_count():
    from tests.test_realizations_gate_rfc0013 import module, outcomes, readiness

    issues = readiness(module(), outcomes(R4_gate={"n": 13, "k": 0, "u": 0, "pl": 0, "complete": True}))
    assert [i["code"] for i in issues] == ["realization_count_mismatch"]
    assert "13" not in issues[0]["message"] and "R4_gate" in issues[0]["message"] and "12" in issues[0]["message"]


@pytest.mark.parametrize("expression", ["env.context.x / 2 <= 3", "env.context.x != 5", f"env.context.x <= {10**400}"])
def test_a_derived_message_does_not_repeat_the_formula(expression):
    module = copy.deepcopy(MODULE)
    module["environment"]["context"] = {"x": 1}
    module["constraints"]["derived"] = [{"require": expression}]
    issues = check_operational(module).issues
    assert issues and all(expression not in issue["message"] and "env.context.x" not in issue["message"] for issue in issues)
    assert all(issue["path"] == ["constraints", "derived", 0, "require"] for issue in issues)


def test_an_objective_entry_message_does_not_repeat_a_submitted_key():
    candidate = copy.deepcopy(CANDIDATE)
    candidate["objective_values"]["accuracy"] = {"mean": 0.9, "std": 0.05, "n": 50, "secret_key_name": 1}
    with pytest.raises(SchemaError) as info:
        library(INCUMBENT, candidate)
    assert all("secret_key_name" not in issue["message"] for issue in info.value.issues)
    assert "secret_key_name" not in str(info.value)


# --- a structural constraint is exactly {expr} or {when, then} --------------------------------------------


def structural_module(entries: list[Any], tvars: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "tvl": {"module": "demo.lang"},
        "tvl_version": "1.9",
        "environment": {"snapshot_id": "2026-12-01T00:00:00Z"},
        "evaluation_set": {"dataset": "d"},
        "tvars": tvars or [{"name": "n", "type": "int", "domain": [1, 2]}],
        "constraints": {"structural": entries},
        "objectives": [{"name": "accuracy", "direction": "maximize"}],
        "promotion_policy": {"dominance": "epsilon_pareto", "min_effect": {"accuracy": 0.01}},
    }


LANG_CONFIG = {"module_id": "demo.lang", "assignments": {"n": 2}}


@pytest.mark.parametrize(
    "entry",
    [{"expr": "n = 1", "when": "n = 2"}, {"expr": "n = 1", "then": "n = 2"}, {"when": "n = 2", "then": "n = 1", "expr": "n = 1"},
     {"when": "n = 2"}, {"then": "n = 1"}, {"expr": "n = 1", "note": "x"}, {"expr": None}, {}],
)
def test_any_other_key_set_is_refused_by_every_reader(entry):
    module = structural_module([entry])
    assert list(validator("tvl.schema.json").iter_errors(module))
    assert "malformed_structural_constraint" in codes(lint_module(module))
    with pytest.raises(StructuralParseError) as info:
        check_structural(module)
    assert any(i["code"] == "malformed_structural_constraint" for i in info.value.issues)
    report = validate_configuration(module, LANG_CONFIG)
    assert not report["ok"] and "malformed_structural_constraint" in codes(report["constraints"])


@pytest.mark.parametrize("entry", [{"expr": "n = 1 or n = 2"}, {"when": "n = 2", "then": "n = 2"}])
def test_the_two_shapes_are_still_accepted(entry):
    module = structural_module([entry])
    assert not list(validator("tvl.schema.json").iter_errors(module))
    assert "malformed_structural_constraint" not in codes(lint_module(module))
    assert check_structural(module).ok
    assert validate_configuration(module, LANG_CONFIG)["ok"]


def test_a_constraint_message_does_not_repeat_the_entry():
    module = structural_module([{"expr": "n = 1", "secret_note": "private text"}])
    with pytest.raises(StructuralParseError) as info:
        check_structural(module)
    for message in [i["message"] for i in lint_module(module) if i["code"] == "malformed_structural_constraint"] + [
        str(info.value)
    ] + [i["message"] for i in info.value.issues]:
        assert "secret_note" not in message and "private text" not in message and "n = 1" not in message


# --- the configuration checker evaluates the formula as written ----------------------------------------------


MEMBERSHIP_TVARS = [{"name": name, "type": "int", "domain": list(range(1, 9))} for name in "abcde"]
MEMBERSHIP_EXPR = " and ".join(f"{name} in {{1, 2, 3, 4, 5, 6, 7}}" for name in "abcde")


def test_membership_in_a_large_conjunction_is_evaluated_directly():
    module = structural_module([{"expr": MEMBERSHIP_EXPR}], MEMBERSHIP_TVARS)
    assert "invalid_structural_expression" not in codes(lint_module(module))
    ones = {name: 1 for name in "abcde"}
    report = validate_configuration(module, {"module_id": "demo.lang", "assignments": ones})
    assert report["ok"] and report["constraints"] == []
    report = validate_configuration(module, {"module_id": "demo.lang", "assignments": {**ones, "c": 8}})
    assert [i["code"] for i in report["constraints"]] == ["constraint_failed"]


def test_the_solver_still_reports_that_it_cannot_expand_such_a_constraint():
    module = structural_module([{"expr": MEMBERSHIP_EXPR}], MEMBERSHIP_TVARS)
    solved = check_structural(module)
    assert not solved.ok and any(i["code"] == "structural_expansion_too_large" for i in solved.issues)


def test_the_direct_evaluation_agrees_with_the_normal_form_on_random_formulas():
    import random

    from tvl.constraints import compile_constraints, evaluate_assignment, parse_expression
    from tvl.structural_sat import Condition, _evaluate_condition

    rng = random.Random(11)
    tvars = [
        {"name": "x", "type": "int", "domain": [1, 2, 3, 4]},
        {"name": "y", "type": "enum[str]", "domain": ["a", "b", "c"]},
        {"name": "z", "type": "bool", "domain": [False, True]},
    ]
    atoms = ["x = 1", "x != 2", "x <= 3", "x > 1", "1 <= x <= 3", "x in {1, 3}", "y = a", "y != 'b'", "y in {a, c}", "z = true", "z != true"]

    def formula(depth: int) -> str:
        if depth == 0 or rng.random() < 0.3:
            return rng.choice(atoms)
        op = rng.choice(["and", "or", "=>", "not"])
        if op == "not":
            return f"not ({formula(depth - 1)})"
        return f"({formula(depth - 1)}) {op} ({formula(depth - 1)})"

    def normal_form_holds(text: str, assignment: dict[str, Any]) -> bool:
        dnf = parse_expression(text, {"x", "y", "z"})
        return any(
            all(_evaluate_condition(Condition(a.path, a.op, a.value, rhs_ident=a.rhs_path, exact=a.exact), assignment) for a in clause)
            for clause in dnf
        )

    for _ in range(300):
        text = formula(3)
        module = structural_module([{"expr": text}], tvars)
        compiled = compile_constraints(module)
        if compiled.parse_issues:
            continue
        assignment = {"x": rng.randint(1, 4), "y": rng.choice("abc"), "z": rng.random() < 0.5}
        for missing in (None, "x", "y"):
            given = {k: v for k, v in assignment.items() if k != missing}
            direct = not evaluate_assignment(compiled, given)["constraints"]
            assert direct == normal_form_holds(text, given), (text, given)


# --- every declared domain member has the declared type ----------------------------------------------------


@pytest.mark.parametrize(
    "tvar",
    [
        {"name": "n", "type": "int", "domain": [1.5]},
        {"name": "n", "type": "int", "domain": {"set": [1, 2.5]}},
        {"name": "n", "type": "int", "domain": [True, 2]},
        {"name": "n", "type": "float", "domain": ["1.5"]},
        {"name": "n", "type": "enum[int]", "domain": [1, 1.5]},
        {"name": "n", "type": "enum[str]", "domain": ["a", 3]},
    ],
)
def test_a_mistyped_domain_member_is_refused_by_the_lint_the_solver_and_the_checker(tvar):
    module = structural_module([], [tvar])
    assert {"invalid_numeric_domain", "invalid_enum_domain"} & set(codes(lint_module(module)))
    with pytest.raises(InvalidDomainError) as solver_info:  # the solver reports a malformed domain as it always has
        check_structural(module)
    assert solver_info.value.code in {"invalid_numeric_domain", "invalid_enum_domain"}
    with pytest.raises(SchemaError) as info:
        validate_configuration(module, {"module_id": "demo.lang", "assignments": {"n": 1}})
    assert info.value.code in {"invalid_numeric_domain", "invalid_enum_domain"}


@pytest.mark.parametrize(
    "tvar",
    [
        {"name": "n", "type": "int", "domain": [3.0, 4]},
        {"name": "n", "type": "float", "domain": [1.5, 2]},
        {"name": "n", "type": "enum[float]", "domain": [1, 2.5]},
        {"name": "n", "type": "enum[int]", "domain": [1, 2]},
        {"name": "n", "type": "enum[str]", "domain": ["a", "b"]},
    ],
)
def test_the_nearest_legitimate_domains_are_still_accepted(tvar):
    module = structural_module([], [tvar])
    assert not ({"invalid_numeric_domain", "invalid_enum_domain"} & set(codes(lint_module(module))))
    assert check_structural(module).ok
    first = tvar["domain"][0]
    assert validate_configuration(module, {"module_id": "demo.lang", "assignments": {"n": first}})["ok"]


# --- callable protocols are part of the type ---------------------------------------------------------------


def callable_module(protocol_a: str, protocol_b: str) -> dict[str, Any]:
    tvars = [
        {"name": "a", "type": f"tuple[callable[{protocol_a}]]", "domain": {"components": [["same"]]}},
        {"name": "b", "type": f"tuple[callable[{protocol_b}]]", "domain": {"components": [["same"]]}},
    ]
    return structural_module([{"expr": "a = b"}], tvars)


def test_different_callable_protocols_do_not_compare():
    module = callable_module("P", "Q")
    assert "constraint_type_mismatch" in codes(lint_module(module))
    solved = check_structural(module)
    assert not solved.ok and any(i["code"] == "constraint_type_mismatch" for i in solved.issues)
    report = validate_configuration(module, {"module_id": "demo.lang", "assignments": {"a": ["same"], "b": ["same"]}})
    assert "constraint_type_mismatch" in codes(report["constraints"])


def test_the_same_callable_protocol_still_compares():
    module = callable_module("P", "P")
    assert "constraint_type_mismatch" not in codes(lint_module(module))
    assert check_structural(module).ok
    assert validate_configuration(module, {"module_id": "demo.lang", "assignments": {"a": ["same"], "b": ["same"]}})["ok"]


# --- the derived lint accepts exactly what the operational parser accepts ---------------------------------


@pytest.mark.parametrize(
    "expression",
    ["env.context.x == 2", "env.context.x != 2", "env.context.x <= 3", "env.context.x = 2", "2 * env.context.x + 1 <= 5",
     "env.context.x + env.context.y >= 1e2", "env.context.x / 2 <= 3", "(env.context.x) <= 3", "env.context.x <= 3 and env.context.y > 1",
     "env.context.x <=", "3 <= env.context.x", "-env.context.x <= 3", f"env.context.x <= {10**400}"],
)
def test_the_derived_lint_and_the_operational_check_accept_the_same_forms(expression):
    module = copy.deepcopy(MODULE)
    module["environment"]["context"] = {"x": 1, "y": 2}
    module["constraints"]["derived"] = [{"require": expression}]
    path = ["constraints", "derived", 0, "require"]
    lint_refuses = any(i["path"] == path and i["severity"] == "error" for i in lint_module(module))
    operational_refuses = any(i["code"] == "unsupported_derived_expression" for i in check_operational(module).issues)
    assert lint_refuses == operational_refuses, expression


def test_double_equals_is_refused_by_both_and_single_equals_by_neither():
    module = copy.deepcopy(MODULE)
    module["environment"]["context"] = {"x": 2}
    for expression, accepted in (("env.context.x == 2", False), ("env.context.x = 2", True)):
        module["constraints"]["derived"] = [{"require": expression}]
        assert (not [i for i in lint_module(module) if i["severity"] == "error"]) is accepted
        assert check_operational(module).ok is accepted


def test_the_other_commands_report_the_version_before_anything_else(tmp_path):
    from tvl_tools.microsim_bridge import cli as bridge_cli

    pack = {"tvl_version": "99.0", "pack": {"module": "acme.pack"}, "requirements": [], "monitors": []}
    path = write(tmp_path, "p.yml", pack)
    code, text = run_tool(lambda: bridge_cli.main(["--dry-run", path]), ["tvl-microsim-bridge"], both=True)
    assert code == 2 and "unknown_tvl_version" in text
    code, text = run_tool(
        lint_cli.main, ["tvl-lint", "--realizations", write(tmp_path, "m.yml", {**MODULE, "tvl_version": None})], both=True
    )
    assert code != 0 and "unknown_tvl_version" in text
