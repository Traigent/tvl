"""A compact table of typing cases, run through all three tools.

``tests/data/constraint_typing_table.jsonl`` holds cases written from the specification alone
(``origin: table``, a thinned copy of an independently produced oracle) and cases for the rulings of
RFC 0015 section 2.7 (``origin: ruling``). Numbers in the file are exact decimal text: read them with
``Decimal``.

Compare rules, per expectation class:

* ``parse_error``, ``bare_word_error``, ``type_error``: the linter, the solver and the configuration
  validator all refuse the formula with the same code (the solver reports a type error as undecided);
* ``domain_value_error``: the linter refuses it; the solver and the configuration check evaluate it;
* ``ok``: no linter error, and the solver and the configuration validator give exactly the listed
  assignments.
"""

from __future__ import annotations

import copy
import itertools
import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

pytest.importorskip("ortools.sat.python.cp_model")

from tvl.constraints import compile_constraints, evaluate_assignment  # noqa: E402
from tvl.lints import lint_module  # noqa: E402
from tvl.model import extract_domains  # noqa: E402
from tvl.operational import check_operational  # noqa: E402
from tvl.structural_parser import StructuralParseError  # noqa: E402
from tvl.structural_sat import check_structural  # noqa: E402

DATA = Path(__file__).parent / "data" / "constraint_typing_table.jsonl"
CASES = [json.loads(line, parse_float=Decimal, parse_int=Decimal) for line in DATA.read_text(encoding="utf-8").splitlines()]
STRUCTURAL = [c for c in CASES if c["section"] == "structural"]
DERIVED = [c for c in CASES if c["section"] == "derived"]

BASE = {
    "tvl": {"module": "corp.validation.test"},
    "environment": {"snapshot_id": "2025-01-01T00:00:00Z"},
    "evaluation_set": {"dataset": "s3://datasets/dev.parquet"},
    "objectives": [{"name": "quality", "direction": "maximize"}],
    "promotion_policy": {"dominance": "epsilon_pareto", "alpha": 0.05, "adjust": "none"},
    "exploration": {"strategy": {"type": "grid"}},
}
CLASS_CODES = {
    "parse_error": {"invalid_structural_expression"},
    "bare_word_error": {"ambiguous_bare_word", "unknown_bare_word"},
    "type_error": {"constraint_type_mismatch", "undeclared_tvar"},
    "domain_value_error": {"constraint_value_out_of_domain"},
}
ALL_CODES = set().union(*CLASS_CODES.values())


def plain(value):
    """A Decimal tree as Python values for a YAML-like module (integers stay integers)."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() and "E" not in str(value) and "." not in str(value) else float(value)
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    return value


def canon(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal, Fraction)):
        return value if isinstance(value, Fraction) else Fraction(str(value))
    if isinstance(value, (list, tuple)):
        return tuple(canon(v) for v in value)
    return value


def canon_assignment(assignment):
    return tuple(sorted((k, canon(v)) for k, v in assignment.items()))


def module_for(case):
    module = copy.deepcopy(BASE)
    module["tvars"] = plain(case["variables"])
    module["constraints"] = {"structural": [{"expr": case["expr"]}]}
    return module


def lint_codes(module):
    return {i["code"] for i in lint_module(module) if i["severity"] == "error" and i["code"] in ALL_CODES}


def solver_outcome(module):
    try:
        result = check_structural(module)
    except StructuralParseError as exc:
        return "refused", exc.code, None
    if getattr(result, "undecided", False):
        return "refused", result.issues[0]["code"], None
    return "decided", None, result


def config_codes(compiled):
    return {issue["code"] for issue in compiled.parse_issues}


def expected_code(case):
    code = case.get("code")
    return "constraint_type_mismatch" if code == "constraint_operator_type_mismatch" else code


def space(module):
    domains = extract_domains(module["tvars"])
    names, lists = [], []
    for name, domain in domains.items():
        names.append(name)
        if domain.kind == "enum":
            lists.append(list(domain.values))
        elif domain.kind == "bool":
            lists.append(list(domain.bool_values))
        else:
            lists.append([domain.decode_exact(i) for i in range(int(domain.index_lower()), int(domain.index_upper()) + 1)])
    return names, lists


@pytest.mark.parametrize("case", STRUCTURAL, ids=[c["id"] for c in STRUCTURAL])
def test_structural_case(case):
    module = module_for(case)
    expect = case["expect"]
    linted = lint_codes(module)
    kind, solver_code, result = solver_outcome(module)
    compiled = compile_constraints(module)
    if expect == "ok":
        assert not linted
        assert kind == "decided"
        assert not compiled.parse_issues
        allowed = {canon_assignment(a) for a in case["allowed_assignments"]}
        assert result.ok == bool(allowed)
        if result.ok:
            assert canon_assignment(result.assignment) in allowed
        names, lists = space(module)
        satisfying = set()
        for combo in itertools.product(*lists):
            assignment = dict(zip(names, combo))
            if not evaluate_assignment(compiled, assignment)["constraints"]:
                satisfying.add(canon_assignment(assignment))
        assert satisfying == allowed
        return
    if expect == "domain_value_error":
        assert linted == {"constraint_value_out_of_domain"}
        assert kind == "decided" and not compiled.parse_issues
        return
    code = expected_code(case)
    assert code in CLASS_CODES[expect]
    assert code in linted and linted <= CLASS_CODES[expect]
    assert kind == "refused" and solver_code == code
    assert config_codes(compiled) == {code}


@pytest.mark.parametrize("case", DERIVED, ids=[c["id"] for c in DERIVED])
def test_derived_case(case):
    module = copy.deepcopy(BASE)
    module["tvars"] = plain(case["variables"])
    module["environment"] = {"snapshot_id": "x", "context": plain(case["context"])}
    module["constraints"] = {"derived": [{"require": case["expr"]}]}
    module["exploration"] = {"budgets": {"max_trials": 1}}
    codes = [issue["code"] for issue in check_operational(module).issues]
    if case["expect"] == "ok":
        assert codes == ([] if case["holds"] else ["derived_constraint_violation"])
    else:
        assert codes and codes != ["derived_constraint_violation"]
        if case.get("code") and case["code"] not in {"non_linear_derived", "derived_references_tvar"}:
            # S section 10.3 gives the lint, not the operational check, non_linear_derived and
            # derived_references_tvar; the operational check reports the form and the symbol.
            assert codes[0] == case["code"]


def test_the_table_carries_both_origins():
    assert {c["origin"] for c in CASES} == {"table", "ruling"}
