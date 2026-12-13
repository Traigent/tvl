"""The one reading of a module's structural constraints (RFC 0015 section 2.7).

``analyse_structural`` returns the complete, ordered issue list for the constraints of a module
and the parsed form of every formula. The linter, the structural solver and the configuration
checker all call it, so they report the same issues in the same order with the same constraint
index and path, and they all build an implication from the parsed ``when`` and ``then``
formulas, never from text.

Order: constraints by index; within a constraint its shape, then ``when``, ``then``, ``expr``.
A formula is refused for the first class found, in the order parse error, bare word, type
error (the class is chosen by :func:`tvl.constraint_typing.check_formula`); every issue of
that class is listed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional

from .constraint_typing import VarType, check_formula
from .structural_parser import DNF, StructuralParseError, formula_dnf, parse_formula

Issue = Dict[str, Any]

FIELDS = ("when", "then", "expr")
MALFORMED = "malformed_structural_constraint"
NOT_A_STRING = "invalid_constraint_expression"
INVALID_EXPRESSION = "invalid_structural_expression"


@dataclass
class Formula:
    """One ``when``, ``then`` or ``expr`` text, read alone."""

    name: str
    path: List[Any]
    tree: Any = None  # the syntax tree; None when the text did not parse
    dnf: Optional[DNF] = None
    issues: List[Issue] = field(default_factory=list)


@dataclass
class ConstraintEntry:
    index: int
    entry: Any
    formulas: Dict[str, Formula] = field(default_factory=dict)
    issues: List[Issue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues


@dataclass
class Analysis:
    entries: List[ConstraintEntry]

    @property
    def issues(self) -> List[Issue]:
        return [issue for entry in self.entries for issue in entry.issues]


def _issue(code: str, message: str, index: int, path: List[Any]) -> Issue:
    return {"code": code, "message": message, "severity": "error", "constraint_index": index, "path": path}


def _read_formula(
    name: str,
    text: Any,
    index: int,
    base: List[Any],
    variables: Optional[Mapping[str, VarType]],
    cvar_names: Iterable[str],
) -> Formula:
    path = base + [name]
    formula = Formula(name=name, path=path)
    if not isinstance(text, str):
        formula.issues.append(_issue(NOT_A_STRING, "Structural constraint expressions must be strings", index, path))
        return formula
    if not text.strip():
        formula.issues.append(
            _issue(
                INVALID_EXPRESSION,
                "Empty or whitespace-only formula is not a valid constraint expression",
                index,
                path,
            )
        )
        return formula
    try:
        formula.tree = parse_formula(text.strip())
        formula.dnf = formula_dnf(formula.tree)
    except StructuralParseError as err:
        formula.tree = None
        formula.dnf = None
        formula.issues.append(_issue(err.code, str(err), index, path))
        return formula
    if variables is not None:
        for problem in check_formula(formula.dnf, variables, cvar_names):
            clause, literal = problem.pop("clause"), problem.pop("literal")
            formula.issues.append(
                {**problem, "constraint_index": index, "path": path + ["literal", clause, literal]}
            )
    return formula


def analyse_formula(
    text: Any, variables: Optional[Mapping[str, VarType]] = None, cvar_names: Iterable[str] = ()
) -> Formula:
    """One formula text read alone (a single ``expr``); its issues have no constraint index."""
    return _read_formula("expr", text, -1, [], variables, frozenset(cvar_names))


def _shape_issue(index: int, entry: Any) -> Optional[Issue]:
    base = ["constraints", "structural", index]
    if not isinstance(entry, dict):
        return _issue(MALFORMED, f"Structural constraint at index {index} must be an object", index, base)
    # Exactly the keys {expr} or {when, then}, as the schema says: an entry with any other key set is
    # refused (a guard beside an expr is never ignored), never compiled to zero constraints. The message
    # names the index and repeats nothing of the entry.
    keys = set(entry.keys())
    well_formed = (keys == {"expr"} and entry["expr"] is not None) or (
        keys == {"when", "then"} and entry["when"] is not None and entry["then"] is not None
    )
    if not well_formed:
        return _issue(
            MALFORMED,
            f"Structural constraint at index {index} does not match the required {{when, then}} or {{expr}} shape",
            index,
            base,
        )
    return None


def analyse_structural(
    structural: Any,
    variables: Optional[Mapping[str, VarType]],
    cvar_names: Iterable[str] = (),
) -> Analysis:
    """Read every structural constraint; ``variables`` is ``Gamma`` (None skips the type check)."""
    cvars = frozenset(cvar_names)
    if not isinstance(structural, list):
        return Analysis(entries=[])
    entries: List[ConstraintEntry] = []
    for index, entry in enumerate(structural):
        record = ConstraintEntry(index=index, entry=entry)
        entries.append(record)
        shape = _shape_issue(index, entry)
        if shape is not None:
            record.issues.append(shape)
            continue
        base = ["constraints", "structural", index]
        for name in FIELDS:
            if entry.get(name) is None:
                continue
            formula = _read_formula(name, entry[name], index, base, variables, cvars)
            record.formulas[name] = formula
            record.issues.extend(formula.issues)
    return Analysis(entries=entries)


def structural_section(module: Mapping[str, Any]) -> Any:
    constraints = module.get("constraints") or {}
    return constraints.get("structural") or []
