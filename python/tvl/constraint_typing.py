"""The type rules for structural constraints, in one place (formal semantics section 4).

``check_formula`` is the only code that decides whether a constraint atom is well typed. The
solver (``tvl-check-structural``), the configuration validator (``tvl-config-validate``) and the
lint (``tvl-validate``) all call it, so they cannot disagree.

Tokens keep their kind (number, string, boolean, bare word, tuple) from the parser to here and
nothing is ever coerced: a quoted ``'1'`` is a string, ``true`` is a boolean, ``1`` is a number.
The rules, with ``elem`` of formal semantics Definition 4.2:

* T-Eq, T-Neq   ``x = v`` needs ``v : elem(type of x)``.
* T-Cmp         ``x < n`` needs ``elem(x)`` in {int, float} and a number ``n`` of that type: a fractional
                number is a float, so it is not an ``int`` literal.
* T-Interval    ``a <= x <= b`` needs ``elem(x)`` in {int, float}; the bounds are numbers.
* T-TVarEq      ``x = y`` needs ``elem(x) = elem(y)`` (no numeric widening).
* T-Mem         ``x in S`` needs every member of ``S`` to have the type ``elem(x)`` has.
* T-Tuple*      a tuple compares component by component, with the same arity.

A bare word (RFC 0015 section 2.7) names a declared variable if there is one, else it is a string;
it is an error when it is both a variable and a member of the left variable's domain
(``ambiguous_bare_word``) and when it is neither (``unknown_bare_word``).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from .model import bounded_fraction, extract_domains
from .structural_parser import DNF, Literal

TYPE_MISMATCH = "constraint_type_mismatch"
AMBIGUOUS_BARE_WORD = "ambiguous_bare_word"
UNKNOWN_BARE_WORD = "unknown_bare_word"
UNDECLARED_TVAR = "undeclared_tvar"
CVAR_IN_CONSTRAINT = "cvar_in_structural_constraint"

Issue = Dict[str, Any]

_ORDERING = {"<", "<=", ">", ">="}
_BARE_WORD_CODES = frozenset({AMBIGUOUS_BARE_WORD, UNKNOWN_BARE_WORD})
_NUMERIC = ("int", "float")


@dataclass(frozen=True)
class VarType:
    """``elem`` of a declared TVAR type: bool, int, float, str, callable or tuple."""

    elem: str
    components: Tuple["VarType", ...] = ()
    # The string members the domain lists, for the bare-word guards; None when it lists none
    # (a registry domain is resolved outside TVL, so nothing is known about its members).
    members: Optional[frozenset] = None
    resolved: bool = True
    # ``enum[T]`` as a tuple component: it and its element type ``T`` are different types (T-TupleVarEq).
    enum: bool = False
    # ``callable[P]``: the protocol P. Two callable types are the same type only when their protocols are.
    protocol: Optional[str] = None

    def describe(self) -> str:
        if self.elem == "tuple":
            return "tuple[" + ", ".join(part.describe() for part in self.components) + "]"
        return self.elem


def _split_arguments(text: str) -> List[str]:
    parts: List[str] = []
    depth = 0
    current = ""
    for ch in text:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += ch
    if current.strip():
        parts.append(current.strip())
    return parts


def parse_type(raw: str) -> Optional[VarType]:
    """The :class:`VarType` of a declared type string, or None when it is not a TVL type."""
    text = "".join(raw.split())
    lowered = text.lower()
    if lowered in {"bool", "int", "float", "str"}:
        return VarType(lowered)
    if lowered.startswith("enum[") and lowered.endswith("]"):
        inner = parse_type(text[len("enum["):-1])
        return None if inner is None or inner.elem == "tuple" else VarType(inner.elem, enum=True)
    if lowered.startswith("callable[") and text.endswith("]"):
        return VarType("callable", protocol=text[len("callable["):-1])
    if lowered.startswith("tuple[") and text.endswith("]"):
        parts = [parse_type(part) for part in _split_arguments(text[len("tuple["):-1])]
        if not parts or any(part is None for part in parts):
            return None
        return VarType("tuple", tuple(parts))  # type: ignore[arg-type]
    return None


def declared_type(raw: str, values: Optional[Iterable[Any]]) -> Optional[VarType]:
    """The :class:`VarType` of a declaration: its type string and the values its domain lists.

    ``values`` is None or empty for a registry domain, which is resolved outside TVL.
    """
    listed = list(values) if values is not None else []
    parsed = parse_type(raw)
    if parsed is None and "".join(raw.split()).lower() in {"enum", "tuple"}:
        parsed = _type_of_values(listed)  # the declaration states no element type: it is the values'
    if parsed is None:
        return None
    if parsed.elem in {"str", "callable"}:
        return VarType(
            parsed.elem, (), frozenset(v for v in listed if isinstance(v, str)) if listed else None, bool(listed),
            protocol=parsed.protocol,
        )
    return parsed


def _type_of_values(values: List[Any]) -> VarType:
    """The element type of a declaration that states none (``enum``, ``tuple``, dict-form): from its values."""
    if values and all(isinstance(v, (tuple, list)) for v in values) and len({len(v) for v in values}) == 1:
        width = len(values[0])
        return VarType("tuple", tuple(_type_of_values([v[i] for v in values]) for i in range(width)))
    if values and all(isinstance(v, bool) for v in values):
        return VarType("bool")
    if values and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
        return VarType("float" if any(isinstance(v, float) for v in values) else "int")
    return VarType("str")


def _legacy_type(domain: Any) -> VarType:
    """The type of a dict-form (legacy) declaration, which states no type string."""
    if domain.kind in {"bool", "int", "float"}:
        return VarType(domain.kind)
    values = list(domain.values or [])
    base = _type_of_values(values)
    if base.elem == "str":
        return VarType("str", (), frozenset(v for v in values if isinstance(v, str)), bool(values))
    return base


def variable_types(tvars: Any) -> Dict[str, VarType]:
    """``Gamma`` for the solver and the configuration validator: the type of every declared TVAR.

    Raises what :func:`extract_domains` raises for a malformed domain (its callers report it).
    """
    domains = extract_domains(tvars)
    declared: Dict[str, str] = {}
    if isinstance(tvars, list):
        for decl in tvars:
            if isinstance(decl, dict) and isinstance(decl.get("name"), str):
                declared[decl["name"]] = str(decl.get("type") or "")
    types: Dict[str, VarType] = {}
    for name, domain in domains.items():
        if name not in declared:
            types[name] = _legacy_type(domain)
            continue
        # A declaration that states no element type is typed by its values, placeholders included.
        values = None if domain.unresolved and parse_type(declared[name]) is not None else domain.values
        parsed = declared_type(declared[name], values)
        if parsed is not None:
            types[name] = replace(parsed, resolved=False, members=None) if domain.unresolved and parsed.elem in {"str", "callable"} else parsed
    return types


def _describe_token(kind: str, value: Any) -> str:
    if kind == "NUMBER":
        return f"the number {str(value)[:40]}"
    if kind == "STRING":
        return f"the string {str(value)[:40]!r}"
    if kind == "BOOLEAN":
        return f"the boolean {value}"
    if kind == "TUPLE_VAL":
        return f"a tuple of {len(value)} component(s)"
    return f"the word {str(value)[:40]!r}"


def _issue(code: str, message: str) -> Issue:
    return {"code": code, "message": message, "severity": "error"}


def _mismatch(left: str, vtype: VarType, kind: str, value: Any) -> Issue:
    return _issue(TYPE_MISMATCH, f"'{left}' ({vtype.describe()}) cannot be compared with {_describe_token(kind, value)}")


def _is_integral(raw: str) -> bool:
    try:
        return bounded_fraction(raw).denominator == 1
    except (ValueError, ZeroDivisionError):
        return False


def _scalar_ok(vtype: VarType, kind: str, value: Any) -> bool:
    """``v : elem(tau)`` for a literal token (T-Int, T-Float, T-Bool, T-Str and tuples)."""
    if kind == "NUMBER":
        return vtype.elem == "float" or (vtype.elem == "int" and _is_integral(value))
    if kind == "STRING":
        return vtype.elem in {"str", "callable"}
    if kind == "BOOLEAN":
        return vtype.elem == "bool"
    if kind == "TUPLE_VAL":
        return (
            vtype.elem == "tuple"
            and len(vtype.components) == len(value)
            and all(_scalar_ok(part, k, v) for part, (k, v) in zip(vtype.components, value))
        )
    return False


def _same_type(left: VarType, right: VarType) -> bool:
    """T-TVarEq and T-TupleVarEq: equal element types, equal tuple types component by component."""
    if left.elem != right.elem or left.protocol != right.protocol or len(left.components) != len(right.components):
        return False
    return all(
        a.enum == b.enum and _same_type(a, b) for a, b in zip(left.components, right.components)
    )


def _cvar_issue(name: str) -> Issue:
    return _issue(
        CVAR_IN_CONSTRAINT,
        f"'{name}' is a CVAR: calibrated variables are governed but not searched; substitute as a constant if intended",
    )


def _check_value(
    left: str,
    vtype: VarType,
    kind: str,
    value: Any,
    variables: Mapping[str, VarType],
    cvars: frozenset,
    in_set: bool = False,
) -> List[Issue]:
    """One value against the type of ``left`` (T-Eq, T-Neq, T-Mem; a bare word may name a TVAR)."""
    if kind == "IDENT":
        other = variables.get(value)
        if other is None and value in cvars:
            return [_cvar_issue(value)]
        is_member = vtype.members is not None and value in vtype.members
        if other is not None:
            if in_set and not is_member:
                # A set lists values: a TVAR in it has no meaning (RFC 0015 section 2.7).
                return [_issue(
                    UNKNOWN_BARE_WORD,
                    f"the word '{value}' is a declared TVAR, which a set cannot list; quote it if it is a string",
                )]
            if is_member:
                return [_issue(
                    AMBIGUOUS_BARE_WORD,
                    f"the word '{value}' is both a declared TVAR and a value of '{left}'; quote it for the value",
                )]
            if not _same_type(vtype, other):
                return [_mismatch(left, vtype, "IDENT", value)]
            return []
        if not is_member and not (vtype.elem in {"str", "callable"} and not vtype.resolved):
            return [_issue(
                UNKNOWN_BARE_WORD,
                f"the word '{value}' is neither a declared TVAR nor a value of '{left}'; quote it if it is a string",
            )]
        kind = "STRING"
    if not _scalar_ok(vtype, kind, value):
        return [_mismatch(left, vtype, kind, value)]
    return []


def check_literal(
    literal: Literal, variables: Mapping[str, VarType], cvar_names: Iterable[str] = ()
) -> List[Issue]:
    """The typing issues of one atom, in rule order; empty when it is well typed."""
    cvars = frozenset(cvar_names)
    vtype = variables.get(literal.ident)
    if vtype is None:
        if literal.ident in cvars:
            return [_cvar_issue(literal.ident)]
        return [_issue(UNDECLARED_TVAR, f"'{literal.ident}' is not a declared TVAR")]
    if literal.kind == "interval":
        if vtype.elem not in _NUMERIC:
            return [_issue(TYPE_MISMATCH, f"'{literal.ident}' ({vtype.describe()}) is not numeric: an interval needs int or float")]
        lower, upper = literal.values[0], literal.values[1]
        for bound in (lower, upper):
            if not _scalar_ok(vtype, "NUMBER", bound):
                return [_mismatch(literal.ident, vtype, "NUMBER", bound)]
        if bounded_fraction(lower) > bounded_fraction(upper):
            return [_issue(TYPE_MISMATCH, f"the interval bounds {lower[:40]} and {upper[:40]} are out of order (T-Interval needs a <= b)")]
        return []
    types = list(literal.value_types)
    if literal.kind == "membership":
        issues: List[Issue] = []
        for kind, value in zip(types, literal.values):
            issues.extend(_check_value(literal.ident, vtype, kind, value, variables, cvars, in_set=True))
        return issues
    kind, value = types[0], literal.values[0]
    if literal.operator in _ORDERING:
        if vtype.elem not in _NUMERIC:
            return [_issue(TYPE_MISMATCH, f"'{literal.ident}' ({vtype.describe()}) is not numeric: '{literal.operator}' needs int or float")]
        if kind != "NUMBER" or not _scalar_ok(vtype, kind, value):
            return [_mismatch(literal.ident, vtype, kind, value)]
        return []
    return _check_value(literal.ident, vtype, kind, value, variables, cvars)


def check_formula(
    dnf: DNF, variables: Mapping[str, VarType], cvar_names: Iterable[str] = ()
) -> List[Issue]:
    """Every typing issue of every atom of a parsed formula.

    Each issue carries ``clause`` and ``literal``, the indexes of the atom in the DNF. Every atom
    is checked, whatever an evaluation would short-circuit past.
    """
    cvars = set(cvar_names)
    issues: List[Issue] = []
    for clause_index, clause in enumerate(dnf.clauses):
        for literal_index, literal in enumerate(clause):
            for issue in check_literal(literal, variables, cvars):
                issue["clause"] = clause_index
                issue["literal"] = literal_index
                issues.append(issue)
    # Classes are reported in order, parse (before this), bare word, type: the first class found,
    # with every issue of that class.
    words = [i for i in issues if i["code"] in _BARE_WORD_CODES]
    return words or issues
