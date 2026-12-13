"""The constraint grammar (tvl.ebnf, RFC 0015 section 2.7), production by production.

Each production has spellings that are accepted and spellings that are refused; the refused ones
must fail in the one shared parser, with the parse-error code, in every tool.
"""

from __future__ import annotations

import time
from fractions import Fraction

import pytest

pytest.importorskip("ortools.sat.python.cp_model")

from tvl.configuration import validate_configuration  # noqa: E402
from tvl.constraints import ConstraintParseError, parse_expression  # noqa: E402
from tvl.lints import _power_compare, lint_module  # noqa: E402
from tvl.model import InvalidDomainError, bounded_fraction, extract_domains, literal_limit_violation  # noqa: E402
from tvl.structural_sat import check_structural  # noqa: E402

TVARS = [
    {"name": "n", "type": "int", "domain": {"range": [0, 5]}},
    {"name": "x", "type": "float", "domain": {"range": [0, 5], "resolution": 0.5}},
    {"name": "m", "type": "enum[str]", "domain": ["a", "b", "c"]},
    {"name": "t", "type": "tuple[int, int]", "domain": {"components": [[1, 2], [3, 4]]}},
    {"name": "f", "type": "bool", "domain": [True, False]},
    {"name": "g", "type": "bool", "domain": [True, False]},
]
DOMAINS = extract_domains(TVARS)

# production -> (accepted spellings, refused spellings)
TABLE = {
    "formula / implication": (
        ["n = 1 => n = 2", "n = 1 => n = 2 => n = 3", "(n = 1 => n = 2) => n = 3"],
        ["n = 1 =>", "=> n = 1", "n = 1 => => n = 2", "n = 1 =>> n = 2"],
    ),
    "disjunction": (["n = 1 or n = 2", "n = 1 or n = 2 or n = 3"], ["n = 1 or", "or n = 1", "n = 1 or or n = 2", "n = 1 OR n = 2"]),
    "conjunction": (["n = 1 and n = 2", "n = 1 and n = 2 and n = 3"], ["n = 1 and", "and n = 1", "n = 1 && n = 2", "n = 1 AND n = 2"]),
    "unary": (
        ["not n = 1", "not (n = 1)", "(n = 1)", "not (not n = 1)", "((n = 1))"],
        ["not not n = 1", "not", "()", "(n = 1", "n = 1)", "! n = 1", "NOT n = 1"],
    ),
    "equality_atom": (
        ["n = 1", "n != 1", "m = 'a'", 'm = "a"', "f = true", "f != false", "t = (1, 3)", "x = 2.5"],
        ["n == 1", "n === 1", "f = True", "f = False", "n <> 1", "n = ", "= 1", "n 1", "n = = 1"],
    ),
    "comparison_atom": (
        ["n > 1", "n >= 1", "n < 4", "n <= 4", "x > 1.5", "x <= -0.5", "n > 1e0"],
        ["n >", "> 1", "n >> 1", "n => 1 2", "n > 1 2", "n =< 1", "n > +1"],
    ),
    "interval_atom": (
        ["1 <= n <= 3", "1 < n < 3", "1 <= n < 3", "0.5 <= x <= 2.5"],
        ["1 >= n >= 3", "1 <= n", "n <= 3 <= 4", "1 <= <= 3", "1 = n = 3", "1 <= 2 <= 3", "1 <= n <= "],
    ),
    "tvar_eq_atom": (["n = n", "m != m", "f = g"], ["n = = g", "f g", "f ="]),
    "membership_atom": (
        ["n in {1}", "n in {1, 2}", "m in {'a', 'b'}", "m in {a}", "f in {true}", "t in {(1, 3)}"],
        ["n in []", "n in [1]", "n in {}", "n in {1,}", "n in {,1}", "n in", "n in 1", "n not in {1}", "n IN {1}", "n in (1, 2)", "n in {1 2}"],
    ),
    "constraint_value / bare_word": (
        ["m = a", "m != b", "m in {a, b}", "n = n"],
        ["m = gpt-4o", "m = a-b", "m = and", "m = 1a", "m = a.", "m = .a", "m = a..b"],
    ),
    "number": (
        ["n = 0", "n = -1", "x = 1.5", "x = -0.5", "x = 1e2", "x = 1e+2", "x = 1e-2", "x = 1.5e3", "x = 007"],
        ["n = +1", "n = 1.", "x = .5", "x = 1.e2", "x = 1e", "x = 1e+", "x = 1E2", "x = 1_000", "x = 0x10", "x = 1.5.2", "x = --1", "x = - 1", "x = 1 e2", "x = ٣"],
    ),
    "string": (["m = 'a'", 'm = "a b"', "m = 'it\\'s'", "m = ''"], ["m = 'a", 'm = "a', "m = a'", "m = 'a\\"]),
    "tuple_val": (
        ["t = (1, 3)", "t = (1)", "t = ((1, 2), 3)", "t = (1, 'a', true)"],
        ["t = ()", "t = (1,)", "t = (,1)", "t = (1 3)", "t = (1, 3", "t = 1, 3)", "t = (a, 3)", "t = [1, 3]"],
    ),
    "boolean": (["f = true", "f = false"], ["f = True", "f = False"]),
    "ident": (
        ["n = 1", "n.a = 1", "_n = 1", "n_1 = 1", "a.b.c = 1"],
        ["1n = 1", "n- = 1", "-n = 1", ".n = 1", "n. = 1", "n..a = 1", "n-a = 1", "n$ = 1"],
    ),
}


def _accepted(text: str) -> bool:
    try:
        parse_expression(text, DOMAINS)
    except ConstraintParseError:
        return False
    return True


def _syntax_only(text: str) -> bool:
    """True when the one parser reads ``text`` (typing and unknown names are other checks)."""
    from tvl.structural_parser import parse_expression as parse_structural
    from tvl.structural_sat import _expand_dnf

    try:
        _expand_dnf(parse_structural(text), DOMAINS)
    except ValueError:  # StructuralParseError; matched by base class because another test reloads the module
        return False
    return True


@pytest.mark.parametrize(
    "production, text",
    [(name, text) for name, (good, _bad) in TABLE.items() for text in good],
)
def test_grammar_accepts(production: str, text: str) -> None:
    assert _syntax_only(text), (production, text)


@pytest.mark.parametrize(
    "production, text",
    [(name, text) for name, (_good, bad) in TABLE.items() for text in bad],
)
def test_grammar_refuses(production: str, text: str) -> None:
    assert not _syntax_only(text), (production, text)


@pytest.mark.parametrize("text", ["n in [1]", "n in {}", "n = +1", "n = 1.", "n = 1e", "not not n = 1", "t = ()"])
def test_refused_spellings_fail_closed_in_the_config_validator_with_the_parse_code(text: str) -> None:
    module = {"tvl": {"module": "a.b"}, "tvars": TVARS, "constraints": {"structural": [{"expr": text}]}}
    report = validate_configuration(module, {"module_id": "a.b", "assignments": {"n": 1, "x": 1, "m": "a", "t": [1, 3], "f": True, "g": True}})
    assert report["ok"] is False
    assert [issue["code"] for issue in report["constraints"]] == ["invalid_structural_expression"]


@pytest.mark.parametrize("text", ["n in [1]", "n in {}", "n = +1", "n = 1."])
def test_refused_spellings_are_refused_by_the_solver_with_the_same_code(text: str) -> None:
    from tvl.structural_parser import StructuralParseError

    module = {"tvl": {"module": "a.b"}, "tvars": TVARS, "constraints": {"structural": [{"expr": text}]}}
    with pytest.raises(StructuralParseError) as exc:
        check_structural(module)
    assert exc.value.code == "invalid_structural_expression"


# --- exact numbers: never approximated ------------------------------------------------------------

TINY = "0." + "0" * 4999 + "1"


def test_tiny_literal_is_refused_not_read_as_zero() -> None:
    assert literal_limit_violation(TINY) is not None
    assert "exponent of the normalised value" in literal_limit_violation(TINY)
    module = {
        "tvl": {"module": "a.b"},
        "tvars": [{"name": "x", "type": "float", "domain": {"range": [0, 1], "resolution": 0.5}}],
        "constraints": {"structural": [{"expr": f"x >= {TINY}"}]},
    }
    report = validate_configuration(module, {"module_id": "a.b", "assignments": {"x": 0}})
    assert report["ok"] is False
    assert [issue["code"] for issue in report["constraints"]] == ["invalid_structural_expression"]
    from tvl.structural_parser import StructuralParseError

    with pytest.raises(StructuralParseError):
        check_structural(module)


@pytest.mark.parametrize(
    "text, within",
    [
        ("1e308", True),
        ("1e309", False),
        ("1e-308", True),
        ("1e-309", False),
        ("0." + "0" * 307 + "1", True),
        ("0." + "0" * 308 + "1", False),
        ("1" + "0" * 39, True),
        ("1" + "0" * 40, False),  # trailing zeros are significant digits
        ("0", True),
        ("0.0", True),
        ("0." + "0" * 40, False),
        ("0e5", True),
        ("0e999", False),
        ("0" * 5000 + "1.5", True),
        ("1" * 40, True),
        ("1" * 41, False),
    ],
)
def test_limits_are_on_the_normalised_exponent(text: str, within: bool) -> None:
    assert (literal_limit_violation(text) is None) is within, text


def test_a_number_within_the_limits_is_read_exactly() -> None:
    assert bounded_fraction("0." + "0" * 307 + "1") == Fraction(1, 10**308)
    assert bounded_fraction("0" * 5000 + "1.5") == Fraction(3, 2)
    assert bounded_fraction("-2.5e-3") == Fraction(-1, 400)


# --- _power_compare -------------------------------------------------------------------------------

def test_power_compare_apparent_tie_is_fast_and_decided() -> None:
    p = 1 - Fraction(1, 10**308)
    start = time.monotonic()
    assert _power_compare(p, 10_000_000, p) == -1  # p**n < p for 0 < p < 1
    assert _power_compare(p, 10_000_000, 1 - Fraction(10_000_000, 10**308)) == 1
    assert time.monotonic() - start < 2.0


def test_power_compare_ties_and_near_ties_on_both_sides() -> None:
    base = Fraction(3, 7)
    exact = base**300
    assert _power_compare(base, 300, exact) == 0
    assert _power_compare(base, 300, exact + Fraction(1, 10**300)) == -1
    assert _power_compare(base, 300, exact - Fraction(1, 10**300)) == 1
    half = Fraction(1, 2) ** 1000
    assert _power_compare(Fraction(1, 2), 1000, half) == 0
    assert _power_compare(Fraction(1, 2), 1000, half + Fraction(1, 10**400)) == -1
    assert _power_compare(Fraction(1, 2), 1000, half - Fraction(1, 10**400)) == 1


def test_power_compare_small_exponents_zero_and_one() -> None:
    assert _power_compare(Fraction(1, 2), 1, Fraction(1, 2)) == 0
    assert _power_compare(Fraction(1, 2), 1, Fraction(1, 3)) == 1
    assert _power_compare(Fraction(0), 1000, Fraction(1, 3)) == -1
    assert _power_compare(Fraction(0), 1000, Fraction(0)) == 0
    assert _power_compare(Fraction(1), 1000, Fraction(1)) == 0
    assert _power_compare(Fraction(1), 1000, Fraction(1, 3)) == 1
    assert _power_compare(Fraction(3, 2), 1000, Fraction(10**100)) == 1
    assert _power_compare(Fraction(3, 2), 1000, Fraction(10**300)) == -1


# --- tools agree ----------------------------------------------------------------------------------

def test_config_validator_refuses_fractional_bound_on_int_with_the_solver_code() -> None:
    module = {"tvl": {"module": "a.b"}, "tvars": TVARS, "constraints": {"structural": [{"expr": "n > 1.5"}]}}
    report = validate_configuration(module, {"module_id": "a.b", "assignments": {"n": 2, "x": 1, "m": "a", "t": [1, 3], "f": True, "g": True}})
    assert report["ok"] is False
    assert [issue["code"] for issue in report["constraints"]] == ["constraint_type_mismatch"]
    assert check_structural(module).issues[0]["code"] == "constraint_type_mismatch"


def test_config_validator_types_atoms_that_evaluation_would_skip() -> None:
    # ``n = 9`` is false for the assignment, so ``and`` would never reach ``n > 1.5``.
    module = {"tvl": {"module": "a.b"}, "tvars": TVARS, "constraints": {"structural": [{"expr": "n = 9 and n > 1.5"}]}}
    report = validate_configuration(module, {"module_id": "a.b", "assignments": {"n": 2, "x": 1, "m": "a", "t": [1, 3], "f": True, "g": True}})
    assert [issue["code"] for issue in report["constraints"]] == ["constraint_type_mismatch"]


@pytest.mark.parametrize("quoted", ["true", "false", "1", "1.5", "and", "null"])
def test_a_quoted_token_is_always_a_string_in_every_tool(quoted: str) -> None:
    tvars = [{"name": "m", "type": "enum[str]", "domain": [quoted, "other"]}]
    module = {
        "tvl": {"module": "a.b"},
        "tvl_version": "1.5",
        "environment": {"snapshot_id": "2026-12-01T00:00:00Z"},
        "evaluation_set": {"dataset": "test://x"},
        "tvars": tvars,
        "objectives": [{"name": "quality", "direction": "maximize"}],
        "promotion_policy": {"dominance": "epsilon_pareto", "alpha": 0.05, "min_effect": {"quality": 0.01}},
        "constraints": {"structural": [{"expr": f"m = '{quoted}'"}, {"expr": f"m in {{'{quoted}', 'other'}}"}]},
    }
    errors = [i["code"] for i in lint_module(module) if i.get("severity") == "error"]
    assert errors == []
    assert check_structural(module).ok is True
    assert validate_configuration(module, {"module_id": "a.b", "assignments": {"m": quoted}})["ok"] is True
    assert validate_configuration(module, {"module_id": "a.b", "assignments": {"m": "other"}})["ok"] is False


def test_duplicate_tvar_names_are_refused_by_the_solver_and_the_config_validator() -> None:
    tvars = [
        {"name": "n", "type": "int", "domain": {"range": [0, 5]}},
        {"name": "n", "type": "int", "domain": {"range": [0, 3]}},
    ]
    module = {"tvl": {"module": "a.b"}, "tvars": tvars, "constraints": {"structural": [{"expr": "n >= 1"}]}}
    with pytest.raises(InvalidDomainError) as exc:
        check_structural(module)
    assert exc.value.code == "duplicate_tvar"
    with pytest.raises(Exception) as exc2:
        validate_configuration(module, {"module_id": "a.b", "assignments": {"n": 1}})
    assert getattr(exc2.value, "code", None) == "duplicate_tvar"
    doc = {"tvl": {"module": "a.b"}, "tvars": tvars}
    assert "duplicate_tvar" in [i["code"] for i in lint_module(doc)]


@pytest.mark.parametrize("text", ["f = TRUE", "f = yes", "f = on", "f = FALSE"])
def test_other_spellings_of_a_boolean_are_bare_words_the_type_check_refuses(text):
    # Only the exact spellings True and False are parse errors (tvl.ebnf); any other word is a bare
    # word, and a bare word that is neither a variable nor a member is unknown_bare_word.
    assert _syntax_only(text)
    module = {"tvl": {"module": "a.b"}, "tvars": TVARS, "constraints": {"structural": [{"expr": text}]}}
    assert [i["code"] for i in validate_configuration(module, {"module_id": "a.b", "assignments": {}})["constraints"]] == ["unknown_bare_word"]
    with pytest.raises(ValueError) as caught:
        check_structural(module)
    assert caught.value.code == "unknown_bare_word"
