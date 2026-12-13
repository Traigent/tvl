"""RFC 0015 section 2.7 and 2.10: one constraint language for the solver and the config checks.

Each test names the review finding it closes.
"""

from __future__ import annotations

import time

import pytest

pytest.importorskip("ortools.sat.python.cp_model")

from tvl.configuration import validate_configuration  # noqa: E402
from tvl.constraints import parse_expression  # noqa: E402
from tvl.model import Domain, InvalidDomainError, _domain_from_decl  # noqa: E402
from tvl.structural_parser import StructuralParseError  # noqa: E402
from tvl.structural_sat import check_structural  # noqa: E402


def _module(tvars, *exprs):
    return {
        "tvl_version": "1.5",
        "tvl": {"module": "a.b"},
        "tvars": tvars,
        "constraints": {"structural": [{"expr": e} for e in exprs]},
    }


def _valid(module, assignments):
    return validate_configuration(module, {"module_id": "a.b", "assignments": assignments})["ok"]


FLAG_TRUE = {"name": "f", "type": "bool", "domain": [True]}
N = {"name": "n", "type": "int", "domain": {"range": [0, 5]}}


# F-015: a one-value boolean domain is exactly that value in the solver, the validator and encode.
def test_f015_one_value_bool_domain_in_solver():
    assert check_structural(_module([FLAG_TRUE], "f = false")).ok is False
    assert check_structural(_module([FLAG_TRUE], "f = true")).ok is True


def test_f015_one_value_bool_domain_in_config_validator():
    m = _module([FLAG_TRUE])
    assert _valid(m, {"f": True}) is True
    assert _valid(m, {"f": False}) is False


def test_f015_one_value_bool_domain_in_encode():
    domain = Domain(path="f", kind="bool", values=[True])
    assert domain.encode(True) == 1
    with pytest.raises(ValueError):
        domain.encode(False)


# F-020: a boolean is not a number, also in encode and inside tuples.
def test_f020_bool_is_not_a_number_in_encode():
    with pytest.raises(ValueError):
        Domain(path="n", kind="int").encode(True)
    with pytest.raises(ValueError):
        Domain(path="b", kind="bool").encode(1)


def test_f020_bool_is_not_a_number_inside_tuples():
    tvars = [{"name": "t", "type": "tuple[int, int]", "domain": {"components": [[1, 2], [3, 4]]}}]
    m = _module(tvars)
    assert _valid(m, {"t": [1, 3]}) is True
    assert _valid(m, {"t": [True, 3]}) is False


# F-019: a tuple value given as a YAML list is accepted by the config validator.
def test_f019_tuple_value_as_list_is_accepted():
    m = _module([{"name": "t", "type": "tuple[int, int]", "domain": {"components": [[1, 2], [3, 4]]}}])
    assert _valid(m, {"t": [1, 3]}) is True
    assert _valid(m, {"t": (2, 4)}) is True
    assert _valid(m, {"t": [1, 5]}) is False


# F-011: one parser; chain right-associative; ==, True, False refused naming the right spelling.
def test_f011_chained_implication_is_right_associative():
    tv = [{"name": k, "type": "bool", "domain": [True, False]} for k in "abc"]
    m = _module(tv, "a = true => b = true => c = true")
    # a => (b => c): only a, b true and c false violates it.
    assert _valid(m, {"a": True, "b": False, "c": False}) is True
    assert _valid(m, {"a": True, "b": True, "c": False}) is False


@pytest.mark.parametrize(
    "text, spelling",
    [("n == 1", "="), ("f = True", "true"), ("f = False", "false")],
)
def test_f011_removed_spellings_name_the_right_one(text, spelling):
    from tvl.constraints import ConstraintParseError

    with pytest.raises(ConstraintParseError) as exc:
        parse_expression(text)
    assert exc.value.code == "invalid_structural_expression"
    assert f"'{spelling}'" in str(exc.value)


def test_f011_bare_word_names_a_declared_variable_else_a_string():
    mode = {"name": "mode", "type": "enum[str]", "domain": ["fast", "slow"]}
    assert check_structural(_module([mode], "mode = fast")).ok is True
    with pytest.raises(StructuralParseError) as exc:
        check_structural(_module([mode], "mode = other"))
    assert exc.value.code == "unknown_bare_word"


def test_f011_bare_word_both_variable_and_value_is_ambiguous():
    tv = [
        {"name": "mode", "type": "enum[str]", "domain": ["fast", "other"]},
        {"name": "other", "type": "enum[str]", "domain": ["fast", "other"]},
    ]
    with pytest.raises(StructuralParseError) as exc:
        check_structural(_module(tv, "mode = other"))
    assert exc.value.code == "ambiguous_bare_word"


# F-017: exponents, with the digit and exponent limits.
def test_f017_exponent_is_read_exactly():
    m = _module([{"name": "x", "type": "float", "domain": {"range": [0, 10], "resolution": 0.5}}], "x <= 1e1")
    assert _valid(m, {"x": 10.0}) is True


@pytest.mark.parametrize("text", ["x <= 1e309", "x <= " + "1" * 41, "x <= 1e-309"])
def test_f017_limits_refuse_the_number(text):
    from tvl.constraints import ConstraintParseError

    with pytest.raises(ConstraintParseError) as exc:
        parse_expression(text)
    assert exc.value.code == "invalid_structural_expression"


# F-014: a small literal with a large sample count no longer costs seconds.
def test_f014_power_compare_is_fast_and_exact():
    from tvl.lints import _power_compare

    assert _power_compare(2, 10, 1024) == 0
    assert _power_compare(2, 10, 1000) == 1
    assert _power_compare(2, 10, 1025) == -1
    start = time.monotonic()
    _power_compare(10**18 + 1, 10**6, 10**18)
    assert time.monotonic() - start < 2.0


# F-013: an empty value set is a clean domain error with a code, not a traceback.
@pytest.mark.parametrize("domain", [{"set": []}, []])
def test_f013_empty_value_set_is_a_clean_error(domain):
    with pytest.raises(InvalidDomainError) as exc:
        _domain_from_decl("m", "enum[str]", domain)
    assert exc.value.code == "empty_domain"


# F-016: an ordering of an int variable against a non-integer literal keeps its tool codes.
def test_f016_non_integer_bound_on_an_int_variable_is_undecided_in_the_solver():
    result = check_structural(_module([N], "n > 1.5"))
    assert result.undecided is True
    assert result.issues[0]["code"] == "constraint_type_mismatch"


# T-Eq: a boolean literal against a string enum is a type error in tvl-validate
# (constraint_type_mismatch), so the solver refuses it with constraint_type_mismatch.
def test_boolean_literal_against_string_enum_is_ill_typed_in_the_solver():
    mode = {"name": "m", "type": "enum[str]", "domain": ["true", "false"]}
    result = check_structural(_module([mode], "m = true"))
    assert result.undecided is True
    assert result.issues[0]["code"] == "constraint_type_mismatch"
