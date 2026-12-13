from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Optional

from .versions import check_declared_version
from .model import (
    MAX_LITERAL_DIGITS,
    ExactLiteralLimitError,
    ValidationOptions,
    bounded_fraction,
    exact_to_str,
    extract_validation_options,
    literal_limit_violation,
)


@dataclass
class BudgetSummary:
    max_trials: int | float | None
    max_spend_usd: Optional[float]
    max_wallclock_s: int | float | None
    # True for a positive integer float() cannot hold (issue #224), so the message can say so.
    max_spend_beyond_float: bool = False


@dataclass
class DerivedConstraint:
    expression: str
    symbol: Optional[list] = None
    operator: Optional[str] = None
    value: Optional[Fraction] = None
    legacy_symbols: list[str] = field(default_factory=list)


@dataclass
class OperationalModel:
    validation_options: ValidationOptions
    budget: BudgetSummary
    derived_constraints: list[DerivedConstraint]


@dataclass
class OperationalResult:
    ok: bool
    binding_budget: Optional[str]
    issues: list[dict[str, Any]]


def build_operational_model(module: dict[str, Any]) -> OperationalModel:
    options = extract_validation_options(module)
    exploration = module.get("exploration") or {}
    budgets = exploration.get("budgets") or {}
    budget = BudgetSummary(
        max_trials=_safe_int(budgets.get("max_trials")),
        max_spend_usd=_safe_float(budgets.get("max_spend_usd")),
        max_wallclock_s=_safe_int(budgets.get("max_wallclock_s")),
        max_spend_beyond_float=_positive_int_beyond_float(budgets.get("max_spend_usd")),
    )

    derived_block = (module.get("constraints") or {}).get("derived") or []
    derived_constraints = []
    for entry in derived_block:
        if isinstance(entry, dict) and isinstance(entry.get("require"), str):
            symbol, operator, value, legacy_symbols = _parse_derived_expression(entry["require"])
            derived_constraints.append(
                DerivedConstraint(
                    expression=entry["require"],
                    symbol=symbol,
                    operator=operator,
                    value=value,
                    legacy_symbols=legacy_symbols,
                )
            )

    return OperationalModel(
        validation_options=options,
        budget=budget,
        derived_constraints=derived_constraints,
    )


def check_operational(module: dict[str, Any]) -> OperationalResult:
    check_declared_version(module)
    model = build_operational_model(module)
    issues: list[dict[str, Any]] = []

    if not model.validation_options.skip_budget_checks:
        budget_issues, binding = _validate_budgets(model.budget)
        issues.extend(budget_issues)
        if binding is not None:
            return OperationalResult(ok=False, binding_budget=binding, issues=issues)

    derived_issues, has_error = _validate_derived_constraints(module, model.derived_constraints)
    issues.extend(derived_issues)
    if has_error:
        return OperationalResult(ok=False, binding_budget=None, issues=issues)

    return OperationalResult(ok=True, binding_budget=None, issues=issues)


def _safe_int(value: Any) -> int | float | None:
    if value is None:
        return None
    try:
        return int(value)
    except OverflowError:
        # An infinite count (for example YAML `.inf`) is not a positive integer; the caller rejects it.
        return math.inf if value > 0 else -math.inf
    except (TypeError, ValueError):
        return None


def _is_infinite(value: Any) -> bool:
    # math.isinf() converts ints to float and would overflow on a huge int, so test floats only.
    return isinstance(value, float) and math.isinf(value)


def _positive_int_beyond_float(value: Any) -> bool:
    """True for a positive integer such as 10**400, which has no binary64 value."""
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        return False
    try:
        float(value)
    except OverflowError:
        return True
    return False


def _beyond_limits_probe(derived: DerivedConstraint) -> DerivedConstraint | None:
    """The constraint with its out-of-limits right-hand literal replaced by 0, or None.

    Only a well-formed ``LinExpr OP number`` whose right-hand number is outside the exact limits
    (RFC 0015 section 2.7) qualifies. Callers run the ordinary derived checks on the probe: its
    issue is what a small literal would show.
    """
    parsed = _read_derived(derived.expression)
    if parsed is None or not parsed[4]:
        return None
    symbol, operator, value, legacy, _beyond = parsed
    if not symbol:
        return None
    return DerivedConstraint(
        expression=derived.expression, symbol=symbol, operator=operator, value=value, legacy_symbols=legacy
    )


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except OverflowError:
        # An integer beyond the float range is not a finite budget; the caller rejects infinities.
        return math.inf if value > 0 else -math.inf
    except (TypeError, ValueError):
        return None


def _validate_budgets(budget: BudgetSummary) -> tuple[list[dict[str, Any]], Optional[str]]:
    issues: list[dict[str, Any]] = []
    binding: Optional[str] = None

    if budget.max_trials is not None and (budget.max_trials <= 0 or _is_infinite(budget.max_trials)):
        binding = binding or "max_trials"
        issues.append(
            {
                "code": "invalid_budget_max_trials",
                "message": "exploration.budgets.max_trials must be a positive integer",
                "path": ["exploration", "budgets", "max_trials"],
                "severity": "error",
            }
        )

    # Issue #252: written in accepting form so NaN and infinities are rejected too.
    if budget.max_spend_usd is not None and not (math.isfinite(budget.max_spend_usd) and budget.max_spend_usd >= 0):
        binding = binding or "max_spend_usd"
        message = (
            "exploration.budgets.max_spend_usd must be a finite number >= 0 within the float range"
            if budget.max_spend_beyond_float
            else "exploration.budgets.max_spend_usd must be >= 0"
        )
        issues.append(
            {
                "code": "invalid_budget_max_spend",
                "message": message,
                "path": ["exploration", "budgets", "max_spend_usd"],
                "severity": "error",
            }
        )

    if budget.max_wallclock_s is not None and (budget.max_wallclock_s <= 0 or _is_infinite(budget.max_wallclock_s)):
        binding = binding or "max_wallclock_s"
        issues.append(
            {
                "code": "invalid_budget_max_wallclock",
                "message": "exploration.budgets.max_wallclock_s must be positive",
                "path": ["exploration", "budgets", "max_wallclock_s"],
                "severity": "error",
            }
        )

    return issues, binding


def _flatten_prefixed_symbols(
    prefix: str, value: Any, symbol_table: dict[str, Any], ambiguous: Optional[set[str]] = None
) -> None:
    """Flatten the pinned context into dotted symbols. A path that two entries flatten to
    (``a.b`` beside ``a: {b: ...}``) has no single value, so it is left out of the table: a derived
    precondition that reads it cannot be evaluated, whatever the order of the keys."""
    if ambiguous is None:
        ambiguous = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                continue
            child_prefix = f"{prefix}.{key}" if prefix else key
            _flatten_prefixed_symbols(child_prefix, child, symbol_table, ambiguous)
        return
    if prefix in ambiguous or prefix in symbol_table:
        ambiguous.add(prefix)
        symbol_table.pop(prefix, None)
        return
    symbol_table[prefix] = value


def duplicate_context_paths(context: Any) -> list[str]:
    """The dotted paths that two entries of ``environment.context`` flatten to (``a.b`` beside ``a: {b: ...}``).

    A path is a name, never a value. The list is empty when the context is not a mapping."""
    if not isinstance(context, dict):
        return []
    ambiguous: set[str] = set()
    _flatten_prefixed_symbols("env.context", context, {}, ambiguous)
    return sorted(ambiguous)


# tvl.ebnf: lin_arith_expr = affine_term , { ("+" | "-") , affine_term } , comparison_op , number ;
#           affine_term = [ coefficient , "*" ] , env_ident | coefficient ;   number = -?[0-9]+(.[0-9]+)?(e[+-]?[0-9]+)?
_DERIVED_TOKEN = re.compile(
    r"""\s*(?:
        (?P<number>-?[0-9]+(?:\.[0-9]+)?(?:e[+-]?[0-9]+)?)(?![A-Za-z0-9_.])
      | (?P<ident>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)(?![A-Za-z0-9_.])
      | (?P<cmp><=|>=|<|>|=)(?![<>=!])
      | (?P<op>[+*-])
    )""",
    re.VERBOSE,
)
# Longest expression read: a longer chain of terms is refused, as it is a stack hazard elsewhere.
_DERIVED_MAX_DEPTH = 400
_LIMIT_REFUSED = object()  # a number outside the exact limits (RFC 0015 section 2.7)


def derived_tokens(expression: str) -> list[tuple[str, str]]:
    """The tokens of a derived constraint, read by the one derived tokenizer (the evaluator's).

    Kinds: ``number``, ``ident``, ``cmp``, ``op``, and ``other`` for one character that is not part
    of the grammar (``/``, ``^``, a parenthesis, ...). The linter reads derived text through these
    tokens too, so it cannot see a symbol where the evaluator sees a number (``1e-3``).
    """
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(expression):
        if not expression[pos:].strip():
            break
        match = _DERIVED_TOKEN.match(expression, pos)
        if match is None:
            pos += len(expression[pos:]) - len(expression[pos:].lstrip())
            tokens.append(("other", expression[pos]))
            pos += 1
            continue
        kind = match.lastgroup
        text = match.group(kind)
        # A minus sign belongs to a number only where a value may start (not after a value).
        if kind == "number" and text.startswith("-") and tokens and tokens[-1][0] in {"number", "ident"}:
            tokens.append(("op", "-"))
            text = text[1:]
        tokens.append((kind, text))
        pos = match.end()
        if len(tokens) > 4 * _DERIVED_MAX_DEPTH:
            break
    return tokens


def _derived_tokens(expression: str) -> Optional[list[tuple[str, str]]]:
    """The tokens of a derived constraint, or None when any text is outside the grammar."""
    tokens = derived_tokens(expression)
    if len(tokens) > 4 * _DERIVED_MAX_DEPTH or any(kind == "other" for kind, _text in tokens):
        return None
    return tokens


def _number_value(text: str) -> Any:
    try:
        return bounded_fraction(text)
    except ExactLiteralLimitError:
        return _LIMIT_REFUSED


def _read_derived(expression: str):
    """``(terms, op, value, legacy_symbols, beyond)`` for ``LinExpr OP number``, or None.

    Every literal is read exactly from its text by the one number reader. ``beyond`` is True when
    the right-hand number is outside the limits (its value is then 0); any other literal outside
    them makes the expression unsupported (None).
    """
    tokens = _derived_tokens(expression)
    if tokens is None or len(tokens) < 3:
        return None
    ops = [i for i, (kind, _text) in enumerate(tokens) if kind == "cmp"]
    if len(ops) != 1 or ops[0] != len(tokens) - 2 or tokens[-1][0] != "number":
        return None
    op_text = tokens[ops[0]][1]
    right = _number_value(tokens[-1][1])
    beyond = right is _LIMIT_REFUSED
    value = Fraction(0) if beyond else right
    terms: list = []
    legacy: list[str] = []
    i, end, sign = 0, ops[0], 1
    count = 0
    while True:
        count += 1
        if count > _DERIVED_MAX_DEPTH or i >= end:
            return None
        coefficient: Any = Fraction(1)
        if tokens[i][0] == "number":
            coefficient = _number_value(tokens[i][1])
            if coefficient is _LIMIT_REFUSED:
                return None
            i += 1
            if i < end and tokens[i] == ("op", "*"):
                i += 1
                if i >= end or tokens[i][0] != "ident":
                    return None
                terms.append((sign * coefficient, tokens[i][1]))
                if "." not in tokens[i][1]:
                    legacy.append(tokens[i][1])
                i += 1
            else:
                value -= sign * coefficient  # a constant moves to the right-hand side
        elif tokens[i][0] == "ident":
            terms.append((sign * coefficient, tokens[i][1]))
            if "." not in tokens[i][1]:
                legacy.append(tokens[i][1])
            i += 1
        else:
            return None
        if i == end:
            break
        if tokens[i][0] != "op" or tokens[i][1] not in {"+", "-"}:
            return None
        sign = 1 if tokens[i][1] == "+" else -1
        i += 1
    return terms, "==" if op_text == "=" else op_text, value, list(dict.fromkeys(legacy)), beyond


def _parse_derived_expression(
    expression: str,
) -> tuple[Optional[list], Optional[str], Optional[Fraction], list[str]]:
    parsed = _read_derived(expression)
    if parsed is None or parsed[4]:
        return None, None, None, []
    return parsed[0], parsed[1], parsed[2], parsed[3]


def derived_expression_supported(expression: str) -> bool:
    """True when the operational check reads ``expression`` as ``LinExpr OP number``.

    The one answer for the linter and the checker: a form this refuses is refused by both."""
    return _parse_derived_expression(expression)[0] is not None


def _validate_derived_constraints(
    module: dict[str, Any], constraints: list[DerivedConstraint]
) -> tuple[list[dict[str, Any]], bool]:
    environment = module.get("environment") or {}
    symbol_table: dict[str, Any] = {}
    issues: list[dict[str, Any]] = []
    has_error = False

    context = environment.get("context")
    # A path two entries flatten to has no single value: refused whether or not a constraint reads it.
    if duplicate_context_paths(context):
        has_error = True
        issues.append(
            _derived_error(
                "duplicate_assignment_path",
                "Two entries of environment.context give the same dotted path; give each path once.",
                ["environment", "context"],
            )
        )
    if not constraints:
        return issues, has_error

    if isinstance(context, dict):
        _flatten_prefixed_symbols("env.context", context, symbol_table)

    # Each constraint yields at most one issue, and every issue is an error.
    for idx, derived in enumerate(constraints):
        path = ["constraints", "derived", idx, "require"]
        issue = _derived_constraint_issue(derived, path, symbol_table)
        if issue is not None:
            has_error = True
            issues.append(issue)

    return issues, has_error


def _format_number(value: Fraction) -> str:
    """The decimal text of an exact number: the float spelling when it is exact, else the exact text."""
    as_float = float(value) if abs(value) < 10**300 else None
    if as_float is not None and Fraction(as_float) == value:
        return repr(as_float)
    return exact_to_str(value)


def _format_terms(terms: list) -> str:
    return "[" + ", ".join(f"({_format_number(coeff)}, {name!r})" for coeff, name in terms) + "]"


def _derived_error(code: str, message: str, path: list[Any]) -> dict[str, Any]:
    return {"code": code, "message": message, "path": path, "severity": "error"}


def _derived_shape_issue(derived: DerivedConstraint, path: list[Any]) -> Optional[dict[str, Any]]:
    if "env.bindings." in derived.expression:
        return _derived_error(
            "derived_references_bindings",
            "Operational preconditions must not reference environment.bindings. Bindings are opaque deployment references, not numeric operational symbols.",
            path,
        )
    if derived.legacy_symbols:
        return _derived_error(
            "derived_invalid_symbol_reference",
            (
                "Operational preconditions may reference only env.context.* symbols. "
                f"Found bare symbol(s): {', '.join(derived.legacy_symbols)}."
            ),
            path,
        )
    return None


def _unsupported_form_issue(derived: DerivedConstraint, path: list[Any]) -> dict[str, Any]:
    # The message never repeats the formula (RFC 0015 section 2.7); the path says which one.
    return _derived_error(
        "unsupported_derived_expression",
        "A derived constraint must be of the form symbol OP value where OP is <=, >=, <, >, or =",
        path,
    )


def _context_number(value: Any) -> Optional[Fraction]:
    """The exact value of an ``env.context`` entry, or None when it is not a finite number.

    How the exact value is reached depends on what the YAML reader kept:

    * an integer is exact;
    * a float is read from its shortest round-trip decimal text (``repr``), which is the text the
      author wrote whenever it had at most 17 significant digits (the YAML reader keeps only the
      binary64 value, so the source text itself is not available); the exact binary value is the
      fallback when that text cannot be read;
    A string is no number, whatever it spells.

    A bool is no measurement, and NaN and infinities are not numbers.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        # The number limits (RFC 0015 section 2.7) apply to context values too: at most 40 digits.
        return Fraction(value) if abs(value) < 10**MAX_LITERAL_DIGITS else None
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        text = repr(value)
        if literal_limit_violation(text.lstrip("-")) is not None:
            return None
        try:
            return Fraction(text)
        except ValueError:  # pragma: no cover - repr of a finite float is always a decimal
            return Fraction(value)
    return None


def _sum_derived_terms(
    terms: list, symbol_table: dict[str, Any]
) -> tuple[Optional[str], Fraction, list[str], list[str]]:
    """Sum ``coeff * env value`` exactly over the terms.

    Returns ``(invalid_symbol, total, missing, non_numeric)``; the scan stops at
    the first symbol outside ``env.context.``.
    """
    total_value = Fraction(0)
    missing: list[str] = []
    non_numeric: list[str] = []
    for coeff, sym in terms:
        if not sym.startswith("env.context."):
            return sym, Fraction(0), [], []
        if sym not in symbol_table:
            missing.append(sym)
            continue
        sym_val = symbol_table[sym]
        number = _context_number(sym_val)
        if number is None:
            non_numeric.append(sym)
            continue
        total_value += coeff * number
    return None, total_value, missing, non_numeric


_DERIVED_VIOLATIONS = (
    ("<=", lambda observed, bound: observed > bound),
    (">=", lambda observed, bound: observed < bound),
    ("<", lambda observed, bound: observed >= bound),
    (">", lambda observed, bound: observed <= bound),
    ("==", lambda observed, bound: observed != bound),
    ("=", lambda observed, bound: observed != bound),
)


def _derived_violated(op: Any, numeric_value: Fraction, val: Any) -> bool:
    for name, violated in _DERIVED_VIOLATIONS:
        if op == name:
            return violated(numeric_value, val)
    return False


def _derived_operand_check(
    derived: DerivedConstraint, path: list[Any], symbol_table: dict[str, Any]
) -> tuple[dict[str, Any] | None, Fraction]:
    """Run the shape, symbol and finiteness checks on a supported form; return the first issue and the sum."""
    shape_issue = _derived_shape_issue(derived, path)
    if shape_issue is not None:
        return shape_issue, Fraction(0)

    invalid_symbol, numeric_value, missing, non_numeric = _sum_derived_terms(derived.symbol, symbol_table)
    if invalid_symbol is not None:
        return _derived_error(
            "derived_invalid_symbol_reference",
            f"Operational preconditions may reference only env.context.* symbols; found '{invalid_symbol}'",
            path,
        ), Fraction(0)
    if missing:
        return _derived_error(
            "unknown_derived_symbol",
            f"Derived constraint references unknown environment symbol(s): {', '.join(missing)}",
            path,
        ), Fraction(0)
    if non_numeric:
        return _derived_error(
            "non_numeric_derived_symbol",
            f"Environment symbol(s) '{', '.join(non_numeric)}' must be numeric",
            path,
        ), Fraction(0)
    return None, numeric_value


def _derived_constraint_issue(
    derived: DerivedConstraint, path: list[Any], symbol_table: dict[str, Any]
) -> Optional[dict[str, Any]]:
    if derived.symbol is None or derived.operator is None or derived.value is None:
        shape_issue = _derived_shape_issue(derived, path)
        if shape_issue is not None:
            return shape_issue
        probe = _beyond_limits_probe(derived)
        if probe is None:
            return _unsupported_form_issue(derived, path)
        # Issue #224: the form is right and the literal is what the exact limits refuse. Any ordinary
        # issue of the literal-0 form is what a small literal would show, so it is reported instead.
        probe_issue, _probe_sum = _derived_operand_check(probe, path, symbol_table)
        if probe_issue is not None:
            return probe_issue
        return _derived_error(
            "unsupported_derived_expression",
            "A derived constraint has a numeric literal outside the exact limits (RFC 0015 section 2.7)",
            path,
        )

    issue, numeric_value = _derived_operand_check(derived, path, symbol_table)
    if issue is not None:
        return issue

    op = derived.operator
    val = derived.value
    if _derived_violated(op, numeric_value, val):
        return _derived_error(
            "derived_constraint_violation",
            f"{_format_terms(derived.symbol)}={_format_number(numeric_value)} violates constraint {op} {_format_number(val)}",
            path,
        )
    return None


def check_derived_preconditions(module: dict[str, Any]) -> list[dict[str, Any]]:
    """The derived (operational) preconditions of ``module`` against its pinned environment.

    Returns the issues; every issue is an error. A derived precondition reads only
    ``env.context.*`` symbols, so its value does not depend on a candidate's assignment, and
    this check needs none. It leaves out the exploration budgets, which are not part of a
    candidate's validity."""
    check_declared_version(module)
    model = build_operational_model(module)
    issues, _has_error = _validate_derived_constraints(module, model.derived_constraints)
    return issues
