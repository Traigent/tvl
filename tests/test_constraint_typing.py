"""One type check for constraints (``tvl.constraint_typing``), and the number reader around it.

The linter, the structural solver and the configuration validator all call
``check_formula``; these tests pin the properties the review of the earlier, three-place
implementation found missing.
"""

from __future__ import annotations

import pytest

pytest.importorskip("ortools.sat.python.cp_model")

from tvl.configuration import validate_configuration  # noqa: E402
from tvl.constraint_typing import TYPE_MISMATCH, check_formula, variable_types  # noqa: E402
from tvl.lints import lint_module  # noqa: E402
from tvl.model import bounded_fraction  # noqa: E402
from tvl.operational import check_operational  # noqa: E402
from tvl.structural_parser import parse_expression  # noqa: E402
from tvl.structural_sat import check_structural  # noqa: E402

TVARS = [
    {"name": "n", "type": "int", "domain": {"range": [0, 5]}},
    {"name": "m", "type": "enum[str]", "domain": ["a", "b"]},
    {"name": "t", "type": "tuple[int, str]", "domain": {"components": [[1, 2], ["a", "b"]]}},
]
BASE = {
    "tvl": {"module": "corp.validation.test"},
    "environment": {"snapshot_id": "2025-01-01T00:00:00Z"},
    "evaluation_set": {"dataset": "s3://datasets/dev.parquet"},
    "objectives": [{"name": "quality", "direction": "maximize"}],
    "promotion_policy": {"dominance": "epsilon_pareto", "alpha": 0.05, "adjust": "none"},
    "exploration": {"strategy": {"type": "grid"}},
}


CONSTRAINT_CODES = {
    "constraint_type_mismatch", "invalid_structural_expression", "undeclared_tvar", "ambiguous_bare_word",
    "unknown_bare_word", "constraint_value_out_of_domain",
}


def _module(expr, tvars=TVARS):
    return {**BASE, "tvars": tvars, "constraints": {"structural": [{"expr": expr}]}}


def _all_codes(expr):
    """The code each tool gives ``expr``: (lint errors, solver, configuration validator)."""
    module = _module(expr)
    lint = sorted({i["code"] for i in lint_module(module) if i["severity"] == "error" and i["code"] in CONSTRAINT_CODES})
    try:
        result = check_structural(module)
        solver = result.issues[0]["code"] if getattr(result, "undecided", False) else None
    except ValueError as exc:
        solver = exc.code
    config = sorted({i["code"] for i in validate_configuration(module, {"assignments": {"n": 1, "m": "a", "t": [1, "a"]}})["constraints"]})
    return lint, solver, config


@pytest.mark.parametrize(
    "expr",
    ["m = 1", "m != 1", "m in {'a', 1}", "t = (1, 'a', 2)", "t = ('a', 1)", "n = '1'", "n in {'1'}", "n = true", "m = true"],
)
def test_one_code_for_a_type_error_in_every_tool(expr):
    assert _all_codes(expr) == (["constraint_type_mismatch"], "constraint_type_mismatch", ["constraint_type_mismatch"])


@pytest.mark.parametrize("expr", ["n = 1", "n = 1.0", "0 < n <= 2", "0 <= n < 5", "m = 'a'", "m in {a, b}", "t = (1, 'a')", "n = 1e0"])
def test_well_typed_atoms_are_accepted_by_every_tool(expr):
    assert _all_codes(expr) == ([], None, [])


@pytest.mark.parametrize("expr", ["n < '1'", "n < m", "n <= m", "n > t"])
def test_ordering_needs_a_number_token(expr):
    lint, solver, config = _all_codes(expr)
    assert lint == ["invalid_structural_expression"] and solver == "invalid_structural_expression"
    assert config == ["invalid_structural_expression"]


def test_a_very_long_run_of_exponent_zeros_is_read_not_refused_by_the_interpreter():
    text = "1e" + "0" * 5000
    assert bounded_fraction(text) == 1
    assert _all_codes(f"n = {text}") == ([], None, [])
    # ... while the normalised exponent is still bounded, however long the spelling.
    assert _all_codes("n = 1e" + "0" * 5000 + "999")[1] == "invalid_structural_expression"


def test_a_message_names_only_the_offending_token():
    long_formula = " and ".join(["n = 1"] * 30) + " and m = 1"
    module = _module(long_formula)
    result = check_structural(module)
    assert result.issues[0]["code"] == TYPE_MISMATCH
    assert "n = 1" not in result.issues[0]["message"] and "1" in result.issues[0]["message"]
    lint = [i for i in lint_module(module) if i["code"] == TYPE_MISMATCH]
    assert lint and all(len(i["message"]) < 120 for i in lint)
    report = validate_configuration(module, {"assignments": {}})
    assert all(len(i["message"]) < 120 for i in report["constraints"])


def test_check_formula_lists_every_issue_of_the_first_class_found():
    variables = variable_types(TVARS)
    issues = check_formula(parse_expression("m = 1 and n = 'x' and t = ('a', 1)"), variables)
    assert [i["code"] for i in issues] == [TYPE_MISMATCH] * 3
    # a bare-word error is the class before the type class: it alone is reported
    issues = check_formula(parse_expression("m = zz and n = 'x'"), variables)
    assert [i["code"] for i in issues] == ["unknown_bare_word"]


def _derived(expr, context):
    module = {**BASE, "environment": {"snapshot_id": "x", "context": context}}
    module["constraints"] = {"derived": [{"require": expr}]}
    module["exploration"] = {"budgets": {"max_trials": 1}}
    return [i["code"] for i in check_operational(module).issues]


def test_derived_constraints_are_exact_rationals():
    assert _derived("env.context.a + env.context.b = 0.3", {"a": 0.1, "b": 0.2}) == []
    assert _derived("env.context.a > 0", {"a": 1e-300}) == []
    assert _derived("env.context.a <= 0.00000000000000000000000000000000000000000001", {"a": 1e-44}) == []
    assert _derived("env.context.a < 0.00000000000000000000000000000000000000000001", {"a": 1e-44}) == ["derived_constraint_violation"]
    assert _derived("10 * env.context.a <= 1", {"a": 0.1}) == []


def test_derived_context_values_obey_the_number_limits_and_kinds():
    for value in ("3", None, True, 10**41, float("inf")):
        assert _derived("env.context.a >= 0", {"a": value}) == ["non_numeric_derived_symbol"], value
    assert _derived("env.context.a >= 0", {"a": 10**39}) == []
