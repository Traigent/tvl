"""Findings 8 to 13 of the second outside review of the constraint language (RFC 0015 section 2.7)."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest

from tvl.configuration import validate_configuration
from tvl.constraint_analysis import analyse_structural
from tvl.lints import lint_module
from tvl.model import Domain, extract_domains
from tvl.operational import derived_tokens
from tvl.structural_parser import StructuralParseError
from tvl.structural_sat import build_structural_model, check_structural, number_value

ROOT = Path(__file__).resolve().parents[1]
SHARED = {
    "invalid_structural_expression", "malformed_structural_constraint", "invalid_constraint_expression",
    "ambiguous_bare_word", "unknown_bare_word", "constraint_type_mismatch", "undeclared_tvar",
}


def _module(tvars: list, structural: list, **extra) -> dict:
    return {"tvl": {"module": "m.t"}, "tvl_version": "1.9", "tvars": tvars, "constraints": {"structural": structural, **extra}}


def _lint(module: dict) -> list:
    return [
        (i["code"], i["constraint_index"], i["path"])
        for i in lint_module(module)
        if i["code"] in SHARED and i["path"][:2] == ["constraints", "structural"]
    ]


def _solver(module: dict) -> list:
    try:
        result = check_structural(module)
    except StructuralParseError as exc:
        return [(i["code"], i["constraint_index"], i["path"]) for i in exc.issues]
    return [(i["code"], i["constraint_index"], i["path"]) for i in (getattr(result, "issues", None) or [])]


def _config(module: dict) -> list:
    report = validate_configuration(module, {"module_id": "m.t", "assignments": {}})
    return [(i["code"], i["constraint_index"], i["path"]) for i in report["constraints"] if i["code"] != "constraint_failed"]


# 8 ---------------------------------------------------------------------------------------------


def test_8_a_malformed_when_is_not_joined_with_then_as_text() -> None:
    module = _module(
        [{"name": "x", "type": "int", "domain": {"set": [1, 2]}}],
        [{"when": "x = 1) or (x = 2", "then": "x = 1"}],
    )
    want = [("invalid_structural_expression", 0, ["constraints", "structural", 0, "when"])]
    assert _lint(module) == _solver(module) == _config(module) == want
    with pytest.raises(StructuralParseError):
        build_structural_model(module)


def test_8_the_implication_is_joined_from_parsed_structures() -> None:
    # ``a or b`` as a when and ``c`` as a then: joined as trees, the antecedent keeps its grouping.
    module = _module(
        [{"name": "x", "type": "int", "domain": {"set": [1, 2, 3]}}],
        [{"when": "x = 1 or x = 2", "then": "x = 3"}],
    )
    assert check_structural(module).exact_assignment == {"x": "3"}
    entries = analyse_structural(module["constraints"]["structural"], {}, ()).entries
    assert set(entries[0].formulas) == {"when", "then"}  # each read alone


def test_8_an_overlong_then_cannot_close_a_when() -> None:
    module = _module(
        [{"name": "x", "type": "int", "domain": {"set": [1, 2]}}],
        [{"when": "x = 1", "then": "x = 2) and (x = 1"}],
    )
    assert _lint(module) == _solver(module) == _config(module) == [
        ("invalid_structural_expression", 0, ["constraints", "structural", 0, "then"])
    ]


# 9 ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tvars,expr,count",
    [
        ([{"name": "n", "type": "int", "domain": {"range": [0, 5]}}], "n > 1.5 or n > 2.5", 2),
        ([{"name": "e", "type": "enum[str]", "domain": ["a", "b"]}], "e = zz or e in {yy, a}", 2),
        ([{"name": "n", "type": "int", "domain": {"range": [0, 5]}}], "ghost = 1 or phantom > 2 or n = 'x'", 3),
    ],
)
def test_9_the_three_tools_list_every_issue(tvars: list, expr: str, count: int) -> None:
    module = _module(tvars, [{"expr": expr}])
    lint, solver, config = _lint(module), _solver(module), _config(module)
    assert lint == solver == config
    assert len(lint) == count


# 10 --------------------------------------------------------------------------------------------


def test_10_a_tuple_literal_beyond_binary64_is_read_exactly() -> None:
    module = _module(
        [{"name": "x", "type": "tuple[float]", "domain": {"components": [[1]]}}],
        [{"expr": "x != (2e308)"}],
    )
    assert check_structural(module).ok is True
    assert [i["code"] for i in lint_module(module) if i["path"][:2] == ["constraints", "structural"]] == [
        "constraint_value_out_of_domain"
    ]
    assert validate_configuration(module, {"module_id": "m.t", "assignments": {"x": [1]}})["ok"] is True


def test_10_numbers_are_exact_from_the_token() -> None:
    assert number_value("9007199254740993") == 9007199254740993
    assert number_value("2e308") == 2 * 10**308 and not isinstance(number_value("2e308"), float)
    assert number_value("0.10000000000000000001") == Fraction("0.10000000000000000001")
    assert not isinstance(number_value("0.5"), float)
    assert number_value("2.0") == 2 and isinstance(number_value("2.0"), int)


def test_10_integers_above_two_to_the_53_compare_exactly() -> None:
    tvars = [{"name": "m", "type": "enum[int]", "domain": {"set": [9007199254740992, 9007199254740993]}}]
    assert check_structural(_module(tvars, [{"expr": "m > 9007199254740992"}])).exact_assignment == {"m": "9007199254740993"}
    assert check_structural(_module(tvars, [{"expr": "m > 9007199254740993"}])).ok is False
    assert check_structural(_module(tvars, [{"expr": "9.007199254740993e15 <= m <= 9007199254740993"}])).ok is True


# 11 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["env.context.n >= 1e-3", "env.context.n >= 1.5e+3", "2e0 * env.context.n <= 4E0".lower(), "env.context.n >= -1e1"])
def test_11_a_derived_exponent_is_a_number_in_the_lint(text: str) -> None:
    module = {
        "tvl": {"module": "m.t"}, "tvl_version": "1.9",
        "environment": {"snapshot_id": "2026-12-01T00:00:00Z", "context": {"n": 1}},
        "tvars": [{"name": "x", "type": "bool", "domain": [True, False]}],
        "constraints": {"derived": [{"require": text}]},
    }
    assert [i["code"] for i in lint_module(module) if i["path"][:2] == ["constraints", "derived"]] == []


def test_11_the_lint_reads_derived_text_through_the_evaluators_tokens() -> None:
    assert derived_tokens("env.context.n >= 1e-3") == [("ident", "env.context.n"), ("cmp", ">="), ("number", "1e-3")]
    assert ("other", "/") in derived_tokens("env.context.n / 2 >= 1")
    source = (ROOT / "python" / "tvl" / "lints.py").read_text(encoding="utf-8")
    assert "_IDENTIFIER_TOKEN_RE" not in source


# 12 --------------------------------------------------------------------------------------------


DOMAINS = {
    "int range": ({"name": "v", "type": "int", "domain": {"range": [1, 1]}}, 1),
    "int set": ({"name": "v", "type": "enum[int]", "domain": {"set": [1, 2]}}, 1),
    "int grid": ({"name": "v", "type": "int", "domain": {"range": [0, 6], "resolution": 2}}, 2),
    "float grid": ({"name": "v", "type": "float", "domain": {"range": [0, 1], "resolution": 0.25}}, 1),
    "enum float": ({"name": "v", "type": "enum[float]", "domain": [0.5, 1]}, 1),
}


@pytest.mark.parametrize("name", list(DOMAINS))
def test_12_membership_is_by_value_and_type_family(name: str) -> None:
    decl, member = DOMAINS[name]
    domain = extract_domains([decl])["v"]
    assert domain.contains(member) and domain.contains(float(member)) and domain.contains(Fraction(member))
    assert not domain.contains(True) and not domain.contains("1") and not domain.contains(member + Fraction(1, 3))
    module = _module([decl], [])
    for spelled in (member, float(member)):
        assert validate_configuration(module, {"module_id": "m.t", "assignments": {"v": spelled}})["ok"] is True
    for bad in (True, "1", member + 0.5 if name.startswith("int") else 1.5):
        assert validate_configuration(module, {"module_id": "m.t", "assignments": {"v": bad}})["ok"] is False


def test_12_a_tuple_component_is_a_member_by_value() -> None:
    decl = {"name": "t", "type": "tuple[int,float]", "domain": {"components": [[1, 2], [0.5]]}}
    domain = extract_domains([decl])["t"]
    assert domain.contains([1.0, 0.5]) and domain.contains((1, 0.5)) and domain.contains([2.0, 0.5])
    assert not domain.contains([True, 0.5]) and not domain.contains([1.5, 0.5]) and not domain.contains(["1", 0.5])
    assert Domain(path="v", kind="int").contains(True) is False


def test_12_the_solver_the_checker_and_the_lint_answer_alike() -> None:
    decl = {"name": "v", "type": "int", "domain": {"range": [1, 1]}}
    module = _module([decl], [{"expr": "v = 1.0"}])
    assert check_structural(module).ok is True
    assert [i for i in lint_module(module) if i["code"] == "constraint_value_out_of_domain"] == []
    assert validate_configuration(module, {"module_id": "m.t", "assignments": {"v": 1.0}})["ok"] is True
    out = _module([decl], [{"expr": "v = 2"}])
    assert [i["code"] for i in lint_module(out) if i["code"] == "constraint_value_out_of_domain"] == ["constraint_value_out_of_domain"]


# 13 --------------------------------------------------------------------------------------------


def test_13_the_ebnf_states_the_formal_typing_rules() -> None:
    text = (ROOT / "spec" / "grammar" / "tvl.ebnf").read_text(encoding="utf-8")
    assert "typeof(t1) = typeof(t2)" not in text and "typeof(t) = typeof(a)" not in text
    for rule in ("T-Eq", "T-Cmp", "T-Interval", "T-TVarEq", "T-TupleVarEq", "T-Mem", "T-TupleEq"):
        assert rule in text
    assert "elem(typeof(t1)) = elem(typeof(t2))" in text


def test_13_enum_int_compares_with_int_and_not_with_float() -> None:
    enum_int = {"name": "e", "type": "enum[int]", "domain": {"set": [1, 2]}}
    plain_int = {"name": "i", "type": "int", "domain": {"range": [0, 3]}}
    plain_float = {"name": "f", "type": "float", "domain": {"range": [0, 3], "resolution": 0.5}}
    ok = _module([enum_int, plain_int], [{"expr": "e = i"}])
    assert _lint(ok) == _solver(ok) == _config(ok) == []
    bad = _module([enum_int, plain_float], [{"expr": "e = f"}])
    assert _lint(bad) == _solver(bad) == _config(bad)
    assert [code for code, _, _ in _lint(bad)] == ["constraint_type_mismatch"]
