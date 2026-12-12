from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import Any, Container, Dict, Iterable, List, Mapping, Optional, Sequence

try:  # pragma: no cover - optional dependency
    from ortools.sat.python import cp_model  # type: ignore
except ModuleNotFoundError:  # pragma: no cover - fallback path
    cp_model = None  # type: ignore

from .versions import check_declared_version
from .model import Domain, _exact, extract_domains, flatten_assignments, is_plain_number
from .structural_parser import DNF, StructuralParseError, _literal_from_ast
from .constraint_analysis import analyse_formula, analyse_structural, structural_section
from .constraint_typing import variable_types
from .structural_sat import Condition, _evaluate_condition, _expand_dnf, _integrate_literal


_TRUE_COUNTER = 0


class ConstraintParseError(ValueError):
    """A constraint literal/expression could not be parsed (fail-closed).

    Carries a machine-readable ``code`` so ``compile_constraints`` can surface it
    as a validation issue instead of crashing the CLI or silently swallowing the
    unenforced constraint (issues #49/#51).
    """

    def __init__(self, message: str, code: str = "constraint_parse_error", text: Optional[str] = None) -> None:
        super().__init__(message)
        self.code = code
        self.text = text


@dataclass
class Atom:
    path: str
    op: str
    value: Any
    # ``x = y`` / ``x != y`` between two TVARs (T-TVarEq): the right-hand TVAR path; ``value`` is unused.
    rhs_path: Optional[str] = None
    # Exact rational of a numeric literal, from its source text; comparisons use it, never the
    # binary64 ``value`` (semantics: numeric atoms are exact).
    exact: Optional[Fraction] = field(default=None, compare=False)


@dataclass
class StructuralConstraint:
    antecedent: Optional[List[List[Atom]]]  # DNF (antecedent == [[]] → True); None when its expansion is too large
    consequent: Optional[List[List[Atom]]]  # DNF; None when its expansion is too large
    raw: Any
    # The syntax trees the configuration checker evaluates directly, with no normal form: ``guard`` is
    # the ``when`` tree (None for an ``expr``), ``body`` the ``then`` or ``expr`` tree.
    guard: Any = None
    body: Any = None


@dataclass
class CompiledConstraints:
    domains: Dict[str, Domain]
    constraints: List[StructuralConstraint]
    # Constraints that could not be parsed (unsupported/illegal construct). Kept
    # as issues so callers fail *closed* — an unparseable constraint must not be
    # silently dropped (which would be fail-open, issues #49/#51).
    parse_issues: List[Dict[str, Any]] = field(default_factory=list)
    # ``Gamma`` of the module, which tells a bare word that names a TVAR from a string.
    variables: Mapping[str, Any] = field(default_factory=dict)


def compile_constraints(module: Dict[str, Any]) -> CompiledConstraints:
    check_declared_version(module)
    domains = extract_domains(module.get("tvars", {}))
    variables = variable_types(module.get("tvars", {}))
    cvar_names = {
        d["name"] for d in (module.get("cvars") or []) if isinstance(d, dict) and isinstance(d.get("name"), str)
    }

    # The one reading of the constraints (tvl.constraint_analysis): the issues are the list the
    # linter and the structural solver report too; a constraint with an issue is not compiled.
    analysis = analyse_structural(structural_section(module), variables, cvar_names)
    compiled: List[StructuralConstraint] = []
    parse_issues: List[Dict[str, Any]] = [{**issue, "raw": analysis.entries[issue["constraint_index"]].entry} for issue in analysis.issues]
    for record in analysis.entries:
        if not record.ok:
            continue
        when, then, expr = (record.formulas.get(name) for name in ("when", "then", "expr"))
        guard, body = (None, expr.tree) if expr is not None else (when.tree, then.tree)
        try:
            if expr is not None:
                antecedent, consequent = [[]], _atoms(expr.dnf, variables)
            else:
                antecedent, consequent = _atoms(when.dnf, variables), _atoms(then.dnf, variables)
        except StructuralParseError:
            # The solver's clause expansion is too large for this constraint. The configuration
            # checker does not need it (it evaluates the tree), so this is not an issue of the
            # constraint; the solver refuses the module in check_structural_satisfiable.
            antecedent = consequent = None
        compiled.append(
            StructuralConstraint(antecedent=antecedent, consequent=consequent, raw=record.entry, guard=guard, body=body)
        )

    return CompiledConstraints(domains=domains, constraints=compiled, parse_issues=parse_issues, variables=variables)


def _atoms(dnf: DNF, variables: Mapping[str, Any]) -> List[List[Atom]]:
    """The atoms of a formula that has no issue: its DNF with sets and intervals expanded."""
    return [
        [
            Atom(path=cond.ident, op=cond.operator, value=cond.value, rhs_path=cond.rhs_ident, exact=cond.exact)
            for cond in clause
        ]
        for clause in _expand_dnf(dnf, variables)
    ]


def parse_expression(
    expr: Any, variables: Optional[Container[str]] = None, cvar_names: Iterable[str] = ()
) -> List[List[Atom]]:
    """The DNF of one constraint formula, read by the one structural parser (the solver's).

    ``variables`` names the declared TVARs, which tells a bare word that names one from a string
    (RFC 0015 section 2.7). When it maps each name to its :class:`~tvl.constraint_typing.VarType`
    the formula is also type checked, over every atom, by the one type check the solver and the
    lint run (:func:`tvl.constraint_typing.check_formula`), before any assignment is evaluated.
    A formula with an issue raises :class:`ConstraintParseError` for the first.
    """
    if expr is None:
        return [[]]
    if not isinstance(expr, str):
        raise ValueError(f"Expression must be a string; got {expr!r}")
    formula = analyse_formula(expr, variables if isinstance(variables, Mapping) else None, cvar_names)
    if formula.issues:
        first = formula.issues[0]
        raise ConstraintParseError(first["message"], code=first["code"], text=expr)
    try:
        return _atoms(formula.dnf, variables if variables is not None else {})
    except StructuralParseError as err:
        raise ConstraintParseError(str(err), code=err.code, text=expr) from None


def check_structural_satisfiable(compiled: CompiledConstraints) -> Dict[str, Any]:
    if cp_model is None:
        raise RuntimeError(
            "OR-Tools is required for structural satisfiability checking. "
            "Install with: pip install ortools"
        )
    if compiled.parse_issues:
        # Fail closed: a constraint that did not parse was dropped from `compiled`, so a
        # solve over the rest could report SAT for a module it never fully read.
        return {
            "ok": False,
            "assignment": None,
            "parse_issues": [issue.get("code") for issue in compiled.parse_issues],
        }
    if any(constraint.antecedent is None for constraint in compiled.constraints):
        return {"ok": False, "assignment": None, "parse_issues": ["structural_expansion_too_large"]}
    model = cp_model.CpModel()
    var_map: Dict[str, cp_model.IntVar] = {}

    for path, domain in compiled.domains.items():
        var_map[path] = _create_variable(model, domain)

    for idx, constraint in enumerate(compiled.constraints):
        _add_implication_clauses(model, var_map, compiled.domains, idx, constraint)

    solver = cp_model.CpSolver()
    status = solver.Solve(model)
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        assignment = {
            path: compiled.domains[path].decode(int(solver.Value(var)))
            for path, var in var_map.items()
        }
        return {"ok": True, "assignment": assignment}

    return {"ok": False, "assignment": None}


def _add_implication_clauses(
    model: cp_model.CpModel,
    var_map: Dict[str, cp_model.IntVar],
    domains: Dict[str, Domain],
    idx: int,
    constraint: StructuralConstraint,
) -> None:
    """Add ``antecedent -> consequent`` as one clause per antecedent disjunct."""
    # A DNF with no clause is false (an empty ``in {}``), never vacuously true.
    antecedent_conjs = constraint.antecedent
    consequent_conjs = constraint.consequent

    for conj_idx, antecedent_atoms in enumerate(antecedent_conjs):
        cond_literals = [_atom_literal(model, var_map, domains, atom) for atom in antecedent_atoms]

        effect_literals: List[cp_model.BoolVar] = []
        for eff_idx, effect_atoms in enumerate(consequent_conjs):
            lit = _conjunction_literal(model, [_atom_literal(model, var_map, domains, atom) for atom in effect_atoms], name=f"cons_{idx}_{conj_idx}_{eff_idx}")
            effect_literals.append(lit)

        clause = effect_literals + [lit.Not() for lit in cond_literals]
        model.AddBoolOr(clause)


def evaluate_assignment(compiled: CompiledConstraints, assignments: Dict[str, Any]) -> Dict[str, Any]:
    flat = flatten_assignments(assignments)
    domain_issues = _assignment_domain_issues(compiled.domains, flat)

    # Every atom path of a compiled constraint names a declared TVAR: compile_constraints
    # refuses an illegal or undeclared one (parse issue), so no atom reaches here without a domain.

    constraint_issues: List[Dict[str, Any]] = []
    for idx, constraint in enumerate(compiled.constraints):
        if not _constraint_holds(constraint, flat, compiled.variables):
            constraint_issues.append({"code": "constraint_failed", "constraint_index": idx, "raw": constraint.raw})

    return {"domains": domain_issues, "constraints": constraint_issues}


def _assignment_domain_issues(domains: Dict[str, Domain], flat: Dict[str, Any]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    for path, domain in domains.items():
        if path not in flat:
            issues.append({"code": "missing_assignment", "path": path, "message": "Missing assignment"})
            continue
        value = flat[path]
        if not domain.contains(value):
            issues.append({"code": "domain_violation", "path": path, "message": f"Value {value!r} outside domain"})
    return issues


def _literal_holds(literal: Any, flat: Dict[str, Any], variables: Mapping[str, Any]) -> bool:
    """Truth of one literal (an atom of the formula, a membership or an interval) under an assignment.

    The literal alone is expanded to conditions (a membership lists its own values, so the expansion
    is as long as the literal), and the one condition evaluator of the solver's witness check reads
    them: equality is exact (a bool is not a number, also inside a tuple; a YAML list is the tuple
    of its components) and ordering is on exact rationals."""
    clauses = _integrate_literal([[]], literal, variables)
    return any(all(_evaluate_condition(condition, flat) for condition in clause) for clause in clauses)


def _tree_holds(node: Any, flat: Dict[str, Any], variables: Mapping[str, Any], negate: bool = False) -> bool:
    """Truth of a syntax tree under an assignment, evaluated as written: no normal form is built, so no
    size limit of the solver applies. A negation moves to the literals, as it does in the solver's
    reading (a missing value makes a literal false, negated or not)."""
    op = node[0]
    if op == "not":
        return _tree_holds(node[1], flat, variables, not negate)
    if op in ("and", "or"):
        conjunction = (op == "and") != negate  # De Morgan: a negated and is an or
        left = _tree_holds(node[1], flat, variables, negate)
        if conjunction:
            return left and _tree_holds(node[2], flat, variables, negate)
        return left or _tree_holds(node[2], flat, variables, negate)
    if op == "=>":
        if negate:  # not (a => b)  is  a and not b
            return _tree_holds(node[1], flat, variables) and _tree_holds(node[2], flat, variables, True)
        return _tree_holds(node[1], flat, variables, True) or _tree_holds(node[2], flat, variables)
    literal = _literal_from_ast(node)
    if negate:
        literal = replace(literal, negated=not literal.negated)
    return _literal_holds(literal, flat, variables)


_ATOM_OPERATORS = frozenset({"==", "!=", "<", "<=", ">", ">="})


def _atom_true(atom: Atom, flat: Dict[str, Any]) -> bool:
    if flat.get(atom.path) is not None and atom.op not in _ATOM_OPERATORS:
        raise ValueError(f"Unsupported operator {atom.op}")
    return _evaluate_condition(
        Condition(atom.path, atom.op, atom.value, rhs_ident=atom.rhs_path, exact=atom.exact), flat
    )


def _atoms_hold(constraint: StructuralConstraint, flat: Dict[str, Any]) -> bool:
    """A constraint given as atoms alone (no syntax tree): ``antecedent`` and ``consequent`` are DNFs, and the
    constraint holds unless some antecedent disjunct holds and no consequent disjunct does. Only a constraint
    built by hand (the characterization tests do) has no tree; ``compile_constraints`` always sets one."""
    antecedent_true = any(all(_atom_true(atom, flat) for atom in cond) for cond in constraint.antecedent or [])
    if not antecedent_true:
        return True
    return any(all(_atom_true(atom, flat) for atom in conj) for conj in constraint.consequent or [])


def _constraint_holds(constraint: StructuralConstraint, flat: Dict[str, Any], variables: Mapping[str, Any]) -> bool:
    if constraint.body is None:
        return _atoms_hold(constraint, flat)
    if constraint.guard is not None and not _tree_holds(constraint.guard, flat, variables):
        return True  # the guard is false: the constraint holds vacuously
    return _tree_holds(constraint.body, flat, variables)


def _create_variable(model: cp_model.CpModel, domain: Domain) -> cp_model.IntVar:
    name = domain.path.replace(".", "_")
    if domain.kind == "bool":
        # Exactly the declared values: [true] is the constant 1, never a free boolean.
        return model.NewIntVar(int(min(domain.bool_values)), int(max(domain.bool_values)), name)
    if domain.kind == "enum":
        return _create_enum_variable(model, domain, name)
    if domain.kind == "int" and not domain.gridded:
        return _create_int_variable(model, domain, name)
    if domain.gridded:
        return _create_float_variable(model, domain, name)
    raise ValueError(f"Unsupported domain type {domain.kind}")


def _create_enum_variable(model: cp_model.CpModel, domain: Domain, name: str) -> cp_model.IntVar:
    values = domain.values or []
    if not values:
        # Fallback to a binary selector
        return model.NewIntVar(0, 1, name)
    return model.NewIntVar(0, len(values) - 1, name)


def _create_int_variable(model: cp_model.CpModel, domain: Domain, name: str) -> cp_model.IntVar:
    lower, upper = domain.index_lower(), domain.index_upper()  # exact endpoints, never binary64
    lb = lower if lower is not None else -10_000
    ub = upper if upper is not None else 10_000
    return model.NewIntVar(lb, ub, name)


def _create_float_variable(model: cp_model.CpModel, domain: Domain, name: str) -> cp_model.IntVar:
    lower, upper = domain.index_lower(), domain.index_upper()  # exact endpoints when known
    lb = lower if lower is not None else -1_000_000
    ub = upper if upper is not None else 1_000_000
    return model.NewIntVar(lb, ub, name)


def _reify_index_membership(
    model: cp_model.CpModel,
    var: cp_model.IntVar,
    allowed: Sequence[int],
    num_values: int,
    lit: cp_model.BoolVar,
) -> None:
    """Constrain ``lit`` to be true iff ``var`` takes one of the ``allowed`` indices.

    Unlike the previous ``var <= max(allowed)`` encoding, this makes no
    assumption that the enum's index order matches its value order — it reifies
    membership over the exact set of satisfying indices, so it is correct for
    unsorted numeric enums (e.g. legacy dict-form tvars, which are not sorted).
    """
    allowed_set = sorted({idx for idx in allowed if 0 <= idx < num_values})
    if not allowed_set:
        model.Add(lit == 0)
        return
    if len(allowed_set) == num_values:
        model.Add(lit == 1)
        return
    member_lits = []
    for idx in allowed_set:
        member = model.NewBoolVar(f"{var.Name()}_eq_{idx}")
        model.Add(var == idx).OnlyEnforceIf(member)
        model.Add(var != idx).OnlyEnforceIf(member.Not())
        member_lits.append(member)
    # lit <=> OR(member_lits)
    model.AddBoolOr(member_lits).OnlyEnforceIf(lit)
    for member in member_lits:
        model.AddImplication(member, lit)


# Reified atom encodings: (constraint when the literal holds, constraint when it does not).
_ATOM_REIFICATIONS: Dict[str, Any] = {
    "==": (lambda var, enc: var == enc, lambda var, enc: var != enc),
    "!=": (lambda var, enc: var != enc, lambda var, enc: var == enc),
    "<": (lambda var, enc: var <= enc - 1, lambda var, enc: var >= enc),
    "<=": (lambda var, enc: var <= enc, lambda var, enc: var >= enc + 1),
    ">": (lambda var, enc: var >= enc + 1, lambda var, enc: var <= enc),
    ">=": (lambda var, enc: var >= enc, lambda var, enc: var <= enc - 1),
}

# Value comparisons used to select the enum indices satisfying an ordering atom.
_VALUE_ORDERINGS: Dict[str, Any] = {
    "<": lambda val, threshold: val < threshold,
    "<=": lambda val, threshold: val <= threshold,
    ">": lambda val, threshold: val > threshold,
    ">=": lambda val, threshold: val >= threshold,
}


def _atom_literal(
    model: cp_model.CpModel,
    var_map: Dict[str, cp_model.IntVar],
    domains: Dict[str, Domain],
    atom: Atom,
) -> cp_model.BoolVar:
    domain = domains.get(atom.path)
    if domain is None:
        raise ValueError(f"Unknown TVAR in constraint: {atom.path}")
    if atom.rhs_path is not None:
        raise ValueError(f"TVAR-to-TVAR equality is not supported by the satisfiability encoder: {atom.path}")
    var = var_map[atom.path]

    if domain.kind == "bool":
        return _bool_atom_literal(model, var, atom)
    if domain.kind == "enum":
        return _enum_atom_literal(model, var, domain, atom)
    return _ordered_atom_literal(model, var, domain, atom)


def _atom_literal_name(atom: Atom) -> str:
    return f"lit_{atom.path.replace('.', '_')}_{atom.op}_{atom.value}"


def _reify_atom(model: cp_model.CpModel, var: cp_model.IntVar, op: str, encoded: int, lit: cp_model.BoolVar) -> None:
    holds, fails = _ATOM_REIFICATIONS[op]
    model.Add(holds(var, encoded)).OnlyEnforceIf(lit)
    model.Add(fails(var, encoded)).OnlyEnforceIf(lit.Not())


def _bool_atom_literal(model: cp_model.CpModel, var: cp_model.IntVar, atom: Atom) -> cp_model.BoolVar:
    if atom.op not in ("==", "!="):
        raise ValueError(f"Unsupported bool operator {atom.op}")
    lit = model.NewBoolVar(_atom_literal_name(atom))
    if not isinstance(atom.value, bool):
        # A number or a string is never equal to a bool.
        model.Add(lit == (0 if atom.op == "==" else 1))
        return lit
    _reify_atom(model, var, atom.op, int(atom.value), lit)
    return lit


def _enum_atom_literal(
    model: cp_model.CpModel,
    var: cp_model.IntVar,
    domain: Domain,
    atom: Atom,
) -> cp_model.BoolVar:
    values = domain.values or []
    encoded = _try_encode_enum(domain, values, atom.value)
    lit = model.NewBoolVar(_atom_literal_name(atom))

    if atom.op in ("==", "!="):
        if encoded is None:
            # A value outside the enum is never equal to the variable.
            model.Add(lit == (0 if atom.op == "==" else 1))
        else:
            _reify_atom(model, var, atom.op, encoded, lit)
        return lit

    if _is_numeric_enum(values) and atom.op in _VALUE_ORDERINGS:
        # Exact threshold (source text), as for ranges: float(atom.value) would round
        # ``1.000000000000000001`` to 1 and flip a strict comparison.
        threshold = atom.exact if atom.exact is not None else _exact(atom.value)
        # Compare enum VALUES against the threshold, not enum indices: the
        # index order is not guaranteed to match value order (legacy
        # dict-form tvars are stored verbatim; only list-form sorts), so we
        # collect the exact set of value-satisfying indices and reify
        # membership over it rather than assuming a contiguous index range.
        holds = _VALUE_ORDERINGS[atom.op]
        allowed = [idx for idx, val in enumerate(values) if holds(_exact(val), threshold)]
        _reify_index_membership(model, var, allowed, len(values), lit)
        return lit

    # Ordering comparison (<, <=, >, >=) on a symbolic (non-numeric) enum
    # has no defined order, so it cannot be encoded soundly. Forcing the
    # literal true (the previous behaviour) made the atom a tautology and
    # the whole clause fail open, letting violating configs pass. Reject it
    # instead — matching the fail-closed `raise` for unsupported operators
    # on ordered domains below (issue #40).
    raise ValueError(
        f"Unsupported ordering operator {atom.op!r} on symbolic enum "
        f"'{atom.path}' (enum values are not ordered)"
    )


def _try_encode_enum(domain: Domain, values: List[Any], value: Any) -> Optional[int]:
    """Index of ``value`` in the enum, or ``None`` if it is not a member."""
    if not values:
        return None
    try:
        return domain.encode(value)
    except ValueError:
        return None


def _is_numeric_enum(values: List[Any]) -> bool:
    return bool(values) and all(is_plain_number(v) for v in values)


def _ordered_atom_literal(
    model: cp_model.CpModel,
    var: cp_model.IntVar,
    domain: Domain,
    atom: Atom,
) -> cp_model.BoolVar:
    lit = model.NewBoolVar(_atom_literal_name(atom))
    if atom.op not in _ATOM_REIFICATIONS:
        raise ValueError(f"Unsupported operator {atom.op}")
    value = atom.value
    if domain.kind in ("int", "float") and is_plain_number(value):
        # A threshold need not be a domain member (Definition 3.6 grid ``origin + i*step``):
        # compare through the exact rational grid index, as structural_sat does.
        exact = atom.exact if atom.exact is not None else _exact(value)
        if domain.gridded:
            origin, grid_step = domain.grid_origin, domain.grid_step
        else:  # a non-gridded int domain is the unit grid, not the float default 1/precision
            origin, grid_step = Fraction(0), Fraction(1)
        idx = (exact - origin) / grid_step
        op = atom.op
        if op in ("==", "!="):
            if idx.denominator != 1:
                model.Add(lit == (0 if op == "==" else 1))
                return lit
            encoded = int(idx)
        elif op == ">=":
            encoded = math.ceil(idx)
        elif op == ">":
            encoded, op = math.floor(idx) + 1, ">="
        elif op == "<=":
            encoded = math.floor(idx)
        else:  # "<"
            encoded, op = math.ceil(idx) - 1, "<="
        _reify_atom(model, var, op, encoded, lit)
        return lit
    _reify_atom(model, var, atom.op, domain.encode(value), lit)
    return lit


def _conjunction_literal(model: cp_model.CpModel, literals: Sequence[cp_model.BoolVar], name: str) -> cp_model.BoolVar:
    if not literals:
        return _true_literal(model)
    if len(literals) == 1:
        return literals[0]
    conj = model.NewBoolVar(name)
    model.AddBoolAnd(literals).OnlyEnforceIf(conj)
    for lit in literals:
        model.AddImplication(conj, lit)
    return conj


def _true_literal(model: cp_model.CpModel) -> cp_model.BoolVar:
    global _TRUE_COUNTER
    _TRUE_COUNTER += 1
    lit = model.NewBoolVar(f"const_true_{_TRUE_COUNTER}")
    model.Add(lit == 1)
    return lit
