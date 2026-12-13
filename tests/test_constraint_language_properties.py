"""Property test of the constraint language over thousands of random modules (fixed seed).

The three tools that read a module's structural constraints (the linter ``tvl-validate``, the
structural solver ``tvl-check-structural`` and the configuration checker ``tvl-config-validate``)
must

(a) report the same issues in the same order, with the same constraint index and path, for parse,
    bare-word and type issues, whatever number of issues one formula has; and
(b) for a valid module, answer as an independent evaluator does: the solver is satisfiable exactly
    when some assignment of the domains satisfies every constraint, and the configuration checker
    accepts exactly the assignments the evaluator accepts, a member written ``1.0`` of an integer
    domain included, except a setting whose digits the configuration digest cannot hold
    (RFC 0015 section 2.2), which it refuses with ``assignment_number_inexact``.

The evaluator below is independent: the generator builds each formula as a tree, renders it to
text and evaluates the tree itself over exact rationals. It calls no product code.
"""

from __future__ import annotations

import itertools
import random
from decimal import Decimal
from fractions import Fraction
from typing import Any

from tvl.configuration import validate_configuration
from tvl.lints import lint_module
from tvl.structural_sat import check_structural
from tvl.yaml_safe import safe_load

SEED = 20261212
MODULES = int(__import__("os").environ.get("TVL_PROPERTY_MODULES", "3000"))
ISSUE_CODES = {
    "invalid_structural_expression",
    "malformed_structural_constraint",
    "invalid_constraint_expression",
    "ambiguous_bare_word",
    "unknown_bare_word",
    "constraint_type_mismatch",
    "undeclared_tvar",
    "cvar_in_structural_constraint",
}

# --- numbers: an exact value and its spellings --------------------------------------------------

INT_POOL = [-2, -1, 0, 1, 2, 3, 4, 5, 9007199254740992, 9007199254740993, 9007199254740994, 90071992547409930]
DEC_POOL = [
    Fraction(1, 10), Fraction(1, 4), Fraction(1, 2), Fraction(3, 4), Fraction(3, 2), Fraction(5, 2),
    Fraction(1, 1000), Fraction(250), Fraction(10),
    Fraction("0.10000000000000000001"), Fraction("0.10000000000000000002"), Fraction("1.00000000000000000001"),
]


def spell(value: Fraction, rng: random.Random, allow_exponent: bool = True) -> str:
    """A spelling of a finite decimal the grammar reads back to the same value."""
    dec = Decimal(value.numerator) / Decimal(value.denominator)
    sign, digits, exponent = dec.normalize().as_tuple()
    text_digits = "".join(str(d) for d in digits)
    plain = format(dec, "f")
    if "." in plain:
        plain = plain.rstrip("0").rstrip(".") if rng.random() < 0.9 else plain
    choices = [plain]
    if "." not in plain:
        choices.append(plain + ".0")
        choices.append(plain + ".00")
    if allow_exponent and value != 0 and rng.random() < 0.35:
        mantissa = text_digits[0] + ("." + text_digits[1:] if len(text_digits) > 1 else "")
        exp10 = int(exponent) + len(text_digits) - 1
        choices.append(f"{'-' if sign else ''}{mantissa}e{rng.choice(['', '+']) if exp10 >= 0 else ''}{exp10}")
    return rng.choice(choices)


def yaml_number(value: Fraction) -> str:
    """A YAML spelling: integers as integers, decimals plainly (the loader keeps their exact text)."""
    if value.denominator == 1:
        return str(value.numerator)
    dec = Decimal(value.numerator) / Decimal(value.denominator)
    return format(dec, "f")


# --- variables ----------------------------------------------------------------------------------


class Var:
    def __init__(self, name: str, type_text: str, domain_yaml: str, members: list, elem: Any) -> None:
        self.name, self.type_text, self.domain_yaml = name, type_text, domain_yaml
        self.members, self.elem = members, elem  # elem: 'int' | 'float' | 'str' | 'bool' | ('tuple', [elem, ...])

    def decl(self) -> str:
        return f'{{name: {self.name}, type: "{self.type_text}", domain: {self.domain_yaml}}}'


def make_var(rng: random.Random, name: str) -> Var:
    kind = rng.choice(["irange", "igrid", "iset", "frange", "fset", "str", "bool", "tuple_if", "tuple_f", "tuple_si"])
    if kind == "irange":
        lo = rng.choice([-1, 0, 1])
        hi = lo + rng.choice([0, 1, 2, 3])
        return Var(name, "int", f"{{range: [{lo}, {hi}]}}", [Fraction(i) for i in range(lo, hi + 1)], "int")
    if kind == "igrid":
        lo = rng.choice([0, 1])
        return Var(name, "int", f"{{range: [{lo}, {lo + 6}], resolution: 2}}", [Fraction(lo + 2 * i) for i in range(4)], "int")
    if kind == "iset":
        values = sorted(set(rng.sample(INT_POOL, rng.randint(2, 4))))
        body = "[" + ", ".join(str(v) for v in values) + "]"
        return Var(name, "enum[int]", body if rng.random() < 0.5 else f"{{set: {body}}}", [Fraction(v) for v in values], "int")
    if kind == "frange":
        step = rng.choice([Fraction(1, 4), Fraction(1, 2), Fraction(1, 10)])
        lo = rng.choice([Fraction(0), Fraction(1, 2)])
        count = rng.randint(2, 5)
        hi = lo + step * (count - 1) + step / 3
        members = [lo + step * i for i in range(count)]
        return Var(
            name, "float",
            f"{{range: [{yaml_number(lo)}, {yaml_number(hi)}], resolution: {yaml_number(step)}}}",
            members, "float",
        )
    if kind == "fset":
        values = rng.sample(DEC_POOL[:6] + DEC_POOL[9:] + [Fraction(2), Fraction(1)], rng.randint(2, 4))
        values = sorted(set(values))
        return Var(name, "enum[float]", "[" + ", ".join(yaml_number(v) for v in values) + "]", values, "float")
    if kind == "str":
        values = rng.sample(["a", "b", "c", "gpt"], rng.randint(2, 3))
        return Var(name, "enum[str]", "[" + ", ".join(f'"{v}"' for v in values) + "]", values, "str")
    if kind == "bool":
        values = rng.choice([[True, False], [True]])
        return Var(name, "bool", "[" + ", ".join("true" if v else "false" for v in values) + "]", values, "bool")
    if kind == "tuple_if":
        ints = rng.sample([1, 2, 3], 2)
        floats = [Fraction(1, 2), Fraction(3, 2)]
        members = [(Fraction(i), f) for i in ints for f in floats]
        comps = f"[[{', '.join(str(i) for i in ints)}], [0.5, 1.5]]"
        return Var(name, "tuple[int,float]", f"{{components: {comps}}}", members, ("tuple", ["int", "float"]))
    if kind == "tuple_f":
        values = [Fraction(1, 10), Fraction("0.10000000000000000001")]
        comps = "[[0.1, 0.10000000000000000001]]"
        return Var(name, "tuple[float]", f"{{components: {comps}}}", [(v,) for v in values], ("tuple", ["float"]))
    values = ["p", "q"]
    members = [(s, Fraction(i)) for s in values for i in (1, 2)]
    return Var(name, "tuple[str,int]", '{components: [["p", "q"], [1, 2]]}', members, ("tuple", ["str", "int"]))


# --- values and the independent evaluator ---------------------------------------------------------


def eq(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, Fraction) or isinstance(b, Fraction):
        return isinstance(a, Fraction) and isinstance(b, Fraction) and a == b
    if isinstance(a, tuple) or isinstance(b, tuple):
        return isinstance(a, tuple) and isinstance(b, tuple) and len(a) == len(b) and all(eq(x, y) for x, y in zip(a, b))
    return a == b


def holds(node: tuple, h: dict) -> bool:
    kind = node[0]
    if kind == "eq":
        return eq(h[node[1]], node[2]) != node[3]
    if kind == "in":
        return any(eq(h[node[1]], v) for v in node[2])
    if kind == "cmp":
        value, op, bound = h[node[1]], node[2], node[3]
        return {"<": value < bound, "<=": value <= bound, ">": value > bound, ">=": value >= bound}[op]
    if kind == "interval":
        value = h[node[1]]
        low, high, strict_low, strict_high = node[2], node[3], node[4], node[5]
        return (value > low if strict_low else value >= low) and (value < high if strict_high else value <= high)
    if kind == "vareq":
        return eq(h[node[1]], h[node[2]]) != node[3]
    if kind == "not":
        return not holds(node[1], h)
    if kind == "and":
        return all(holds(c, h) for c in node[1])
    if kind == "or":
        return any(holds(c, h) for c in node[1])
    if kind == "imp":
        operands = [holds(c, h) for c in node[1]]
        result = operands[-1]
        for left in reversed(operands[:-1]):
            result = (not left) or result
        return result
    raise AssertionError(kind)


def literal_values(node: tuple) -> list:
    """Every literal a formula compares a variable with, with the variable (for the domain check)."""
    kind = node[0]
    if kind == "eq":
        return [(node[1], node[2])]
    if kind == "in":
        return [(node[1], v) for v in node[2]]
    if kind in {"not"}:
        return literal_values(node[1])
    if kind in {"and", "or", "imp"}:
        return [pair for c in node[1] for pair in literal_values(c)]
    return []


def member(var: Var, value: Any) -> bool:
    return any(eq(m, value) for m in var.members)


# --- rendering ------------------------------------------------------------------------------------


def lit_text(value: Any, rng: random.Random) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Fraction):
        return spell(value, rng)
    if isinstance(value, tuple):
        return "(" + ", ".join(lit_text(v, rng) for v in value) + ")"
    return _quote(value, rng)


def _quote(value: str, rng: random.Random) -> str:
    quote = rng.choice(["'", '"'])
    return quote + value + quote


def render(node: tuple, rng: random.Random, texts: dict, parent: int = 0) -> str:
    kind = node[0]
    prec = {"imp": 0, "or": 1, "and": 2, "not": 3}.get(kind, 4)
    if kind == "text":
        text = node[1]
    elif kind == "not":
        child = node[1]
        inner = render(child, rng, texts, 3)
        text = "not " + (inner if child[0] not in {"not", "and", "or", "imp"} else "(" + render(child, rng, texts, 0) + ")")
        if child[0] == "text":
            text = "not (" + child[1] + ")"
    elif kind in {"and", "or"}:
        text = f" {kind} ".join(render(c, rng, texts, prec) for c in node[1])
    elif kind == "imp":
        text = " => ".join(render(c, rng, texts, 1) for c in node[1])
    else:
        text = texts[id(node)]
    if prec < parent or (prec == 4 and rng.random() < 0.08):
        text = "(" + text + ")"
    return text


# --- atoms ----------------------------------------------------------------------------------------


def number_literal(var: Var, rng: random.Random) -> Fraction:
    own = [m for m in var.members if isinstance(m, Fraction)]
    pool = INT_POOL if var.elem == "int" else DEC_POOL + [Fraction(i) for i in range(-1, 4)]
    if var.elem == "int":
        pool = [Fraction(v) for v in pool]
    return rng.choice(own) if own and rng.random() < 0.55 else rng.choice(pool)


def component_literal(elem: Any, rng: random.Random) -> Any:
    if elem == "int":
        return Fraction(rng.choice([1, 2, 3, 4]))
    if elem == "float":
        return rng.choice([Fraction(1, 2), Fraction(3, 2), Fraction(1, 10), Fraction("0.10000000000000000001"), Fraction(2)])
    return rng.choice(["p", "q", "r"])


def value_for(var: Var, rng: random.Random) -> Any:
    if var.elem == "int" or var.elem == "float":
        return number_literal(var, rng)
    if var.elem == "str":
        return rng.choice(var.members) if rng.random() < 0.7 else rng.choice(["a", "b", "c", "gpt", "zed"])
    if var.elem == "bool":
        return rng.choice([True, False])
    if rng.random() < 0.6:
        return rng.choice(var.members)
    return tuple(component_literal(e, rng) for e in var.elem[1])


def make_atom(var: Var, others: list, rng: random.Random, texts: dict, declared: set) -> tuple:
    numeric = var.elem == "int" or var.elem == "float"
    choice = rng.choice(["eq", "eq", "in", "cmp", "interval", "vareq"] if numeric else ["eq", "eq", "in", "vareq"])
    if choice == "vareq":
        same = [o for o in others if o is not var and _same_type(o, var)]
        if same:
            other = rng.choice(same)
            node = ("vareq", var.name, other.name, rng.random() < 0.4)
            texts[id(node)] = f"{var.name} {'!=' if node[3] else '='} {other.name}"
            return node
        choice = "eq"
    if choice == "cmp":
        bound = number_literal(var, rng)
        op = rng.choice(["<", "<=", ">", ">="])
        node = ("cmp", var.name, op, bound)
        texts[id(node)] = f"{var.name} {op} {spell(bound, rng)}"
        return node
    if choice == "interval":
        a, b = sorted([number_literal(var, rng), number_literal(var, rng)])
        strict_low, strict_high = rng.random() < 0.3, rng.random() < 0.3
        node = ("interval", var.name, a, b, strict_low, strict_high)
        texts[id(node)] = f"{spell(a, rng)} {'<' if strict_low else '<='} {var.name} {'<' if strict_high else '<='} {spell(b, rng)}"
        return node
    if choice == "in":
        values = [value_for(var, rng) for _ in range(rng.randint(1, 3))]
        node = ("in", var.name, values)
        texts[id(node)] = f"{var.name} in {{" + ", ".join(_value_text(var, v, rng, declared) for v in values) + "}"
        return node
    value = value_for(var, rng)
    negated = rng.random() < 0.35
    node = ("eq", var.name, value, negated)
    texts[id(node)] = f"{var.name} {'!=' if negated else '='} {_value_text(var, value, rng, declared)}"
    return node


def _value_text(var: Var, value: Any, rng: random.Random, declared: set) -> str:
    if isinstance(value, str):
        # a bare word is a string when it names no declared variable and is a member of the domain
        if value in var.members and value not in declared and rng.random() < 0.5:
            return value
        return _quote(value, rng)
    if isinstance(value, tuple):
        return "(" + ", ".join(_value_text(Var("", "", "", [], e), v, rng, declared) if isinstance(v, str) else lit_text(v, rng) for e, v in zip(var.elem[1], value)) + ")"
    return lit_text(value, rng)


def _same_type(a: Var, b: Var) -> bool:
    return a.elem == b.elem and (not isinstance(a.elem, tuple) or a.type_text == b.type_text)


def make_formula(vars_: list, rng: random.Random, texts: dict, declared: set, depth: int = 0) -> tuple:
    roll = rng.random()
    if depth >= 3 or roll < 0.4:
        return make_atom(rng.choice(vars_), vars_, rng, texts, declared)
    if roll < 0.55:
        return ("not", make_formula(vars_, rng, texts, declared, depth + 1))
    if roll < 0.7:
        return ("imp", [make_formula(vars_, rng, texts, declared, depth + 1) for _ in range(rng.randint(2, 3))])
    kind = "and" if roll < 0.85 else "or"
    return (kind, [make_formula(vars_, rng, texts, declared, depth + 1) for _ in range(rng.randint(2, 3))])


# --- errors ---------------------------------------------------------------------------------------


def error_atoms(vars_: list, rng: random.Random) -> dict:
    """Atoms that are refused: kind -> list of texts (several can be put in one formula)."""
    ints = [v for v in vars_ if v.elem == "int"]
    strs = [v for v in vars_ if v.elem == "str"]
    bools = [v for v in vars_ if v.elem == "bool"]
    tuples = [v for v in vars_ if isinstance(v.elem, tuple)]
    type_errors = [f"{v.name} {rng.choice(['>', '<=', '='])} 1.5" for v in ints]
    type_errors += [f"{v.name} = {rng.choice(['1', '2.5', 'true'])}" for v in strs]
    type_errors += [f"{v.name} = {rng.choice(['1', '0.5', '\"x\"'])}" for v in bools]
    type_errors += [f"{v.name} = (1, 2, 3, 4, 5)" for v in tuples]
    type_errors += [f"{v.name} in {{'x', 1.5}}" for v in ints]
    type_errors += [f"{v.name} = 'x'" for v in ints]
    words = [f"{v.name} = zzword" for v in strs] + [f"{v.name} in {{nothere}}" for v in strs]
    undeclared = ["ghost = 1", "ghost in {1, 2}"]
    return {"type": type_errors or ["ghost > 1"], "bare": words or undeclared, "undeclared": undeclared}


PARSE_ERRORS = [
    "{v} = 1)", "({v} = 1", "{v} == 1", "{v} = True", "{v} =", "{v} = 1 and", "{v} in {{}}", "{v} >=", "{v} = 1e", "{v} = +1",
    "not not {v} = 1", "{v} = 1 or or {v} = 2", "{v} in [1]", "and {v} = 1", "{v} = 1 1", "{v} <> 1", "{v} = 'open",
]


def corrupt(vars_: list, base: str, rng: random.Random) -> str:
    """The text of an invalid formula: a sound formula or'ed with one to three refused atoms."""
    pool = error_atoms(vars_, rng)
    mode = rng.choice(["type", "type", "bare", "parse", "parse", "mixed", "undeclared"])
    pieces = [base]
    if mode == "type":
        pieces += rng.sample(pool["type"], min(len(pool["type"]), rng.randint(1, 3)))
    elif mode == "bare":
        pieces += rng.sample(pool["bare"], min(len(pool["bare"]), rng.randint(1, 2)))
    elif mode == "undeclared":
        pieces += [rng.choice(pool["undeclared"])]
    elif mode == "mixed":
        pieces += [rng.choice(pool["type"]), rng.choice(pool["bare"])]
    else:
        pieces += [rng.choice(PARSE_ERRORS).format(v=rng.choice(vars_).name)]
        if rng.random() < 0.5:
            pieces.insert(rng.randint(0, 1), rng.choice(pool["type"]))
    if mode == "parse":
        return " or ".join(pieces)
    return " or ".join(f"({p})" for p in pieces)


# --- modules --------------------------------------------------------------------------------------


class Case:
    pass


def build_case(rng: random.Random) -> Case:
    case = Case()
    count = rng.randint(1, 3)
    names = rng.sample(["n", "m", "x", "y", "e", "f"], count)
    vars_ = []
    for name in names:
        var = make_var(rng, name)
        vars_.append(var)
    # keep the assignment space small
    while _space(vars_) > 400:
        vars_.pop()
    case.vars = vars_
    declared = {v.name for v in vars_}
    case.invalid = rng.random() < 0.34
    constraint_count = rng.randint(1, 3)
    # a hidden assignment: constraints false under it are usually negated, so many modules are satisfiable
    hidden = {v.name: rng.choice(v.members) for v in vars_}
    case.entries = []
    fix = rng.choice([0.0, 0.0, 0.9])  # a third of the modules are biased to be satisfiable
    bad_slot = rng.randrange(constraint_count) if case.invalid else -1
    for slot in range(constraint_count):
        texts: dict = {}
        if rng.random() < 0.5:
            tree = make_formula(vars_, rng, texts, declared)
            if not holds(tree, hidden) and rng.random() < fix:
                tree = ("not", tree)
            text = render(tree, rng, texts)
            entry = {"expr": text}
            node = tree
            if slot == bad_slot:
                entry = {"expr": corrupt(vars_, text, rng)} if rng.random() < 0.9 else rng.choice(
                    [{"expr": text, "other": "x"}, {"when": text}, {"then": text}, {"expr": 5}, {"expr": "   "}, {"when": text, "then": text, "expr": text}]
                )
            case.entries.append((node, entry))
        else:
            when_tree = make_formula(vars_, rng, texts, declared, 1)
            then_tree = make_formula(vars_, rng, texts, declared, 1)
            implication = ("imp", [when_tree, then_tree])
            if not holds(implication, hidden) and rng.random() < fix:
                # make it true under the hidden assignment: weaken the antecedent
                when_tree = ("not", when_tree) if holds(when_tree, hidden) is False else when_tree
                if not holds(("imp", [when_tree, then_tree]), hidden):
                    then_tree = ("not", then_tree)
                implication = ("imp", [when_tree, then_tree])
            when_text, then_text = render(when_tree, rng, texts), render(then_tree, rng, texts)
            entry = {"when": when_text, "then": then_text}
            if slot == bad_slot:
                field = rng.choice(["when", "then", "both"])
                if field in {"when", "both"}:
                    entry["when"] = corrupt(vars_, when_text, rng)
                if field in {"then", "both"}:
                    entry["then"] = corrupt(vars_, then_text, rng)
            case.entries.append((implication, entry))
    case.texts_ok = not case.invalid
    return case


def _space(vars_: list) -> int:
    total = 1
    for v in vars_:
        total *= len(v.members)
    return total


def yaml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return '"' + value + '"'
    return yaml_number(value)


def module_of(case: Case) -> dict:
    lines = ["tvars:"] + [f"  - {v.decl()}" for v in case.vars] + ["constraints:", "  structural:"]
    for _node, entry in case.entries:
        fields = ", ".join(f"{key}: {_yaml_field(value)}" for key, value in entry.items())
        lines.append(f"    - {{{fields}}}")
    document = safe_load("\n".join(lines))
    document.update({"tvl": {"module": "m.t"}, "tvl_version": "1.9"})
    return document


def _yaml_field(value: Any) -> str:
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return str(value)


def spelled_assignment(case: Case, values: dict, rng: random.Random) -> dict:
    """The configuration, with numbers respelled (an integer as 1.0, a decimal with a trailing zero)."""
    text = []
    for var in case.vars:
        text.append(f"{var.name}: {_spelled(values[var.name], rng)}")
    return safe_load("{" + ", ".join(text) + "}")


def _spelled(value: Any, rng: random.Random) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return '"' + value + '"'
    if isinstance(value, tuple):
        return "[" + ", ".join(_spelled(v, rng) for v in value) + "]"
    if value.denominator == 1 and abs(value) < 10**15 and rng.random() < 0.5:
        return f"{value.numerator}.0"
    return yaml_number(value)


def in_json_form(value: Any) -> bool:
    """RFC 0015 section 2.2: a decimal setting is the value its canonical JSON (binary64) form gives."""
    if isinstance(value, tuple):
        return all(in_json_form(v) for v in value)
    if not isinstance(value, Fraction) or value.denominator == 1:
        return True
    return Fraction(Decimal(repr(float(value)))) == value


def off_domain_values(var: Var, rng: random.Random) -> list:
    pool: list = [True, "x", "1", Fraction(7, 2)]
    if var.elem == "int" or var.elem == "float":
        pool += [Fraction(m) + Fraction(1, 2) for m in var.members[:1]] + [Fraction(1, 3)]
    if var.elem == "bool":
        pool += [Fraction(1), Fraction(0)]
    if isinstance(var.elem, tuple):
        pool += [var.members[0][:-1], var.members[0] + (Fraction(1),), tuple(reversed(var.members[0]))]
    return pool


# --- the run --------------------------------------------------------------------------------------


def lint_issues(module: dict) -> list:
    return [
        (i["code"], i["constraint_index"], i["path"])
        for i in lint_module(module)
        if i["code"] in ISSUE_CODES and list(i.get("path", [])[:2]) == ["constraints", "structural"]
    ]


def solver_issues(module: dict) -> list:
    try:
        result = check_structural(module)
    except Exception as exc:  # noqa: BLE001
        issues = getattr(exc, "issues", None)
        assert issues is not None, f"the solver raised {type(exc).__name__} without its issue list: {exc}"
        return [(i["code"], i["constraint_index"], i["path"]) for i in issues]
    if getattr(result, "undecided", False) and result.issues and all(i["code"] in ISSUE_CODES for i in result.issues):
        return [(i["code"], i["constraint_index"], i["path"]) for i in result.issues]
    return []


def config_issues(module: dict) -> list:
    report = validate_configuration(module, {"module_id": "m.t", "assignments": {}})
    return [(i["code"], i["constraint_index"], i["path"]) for i in report["constraints"] if i["code"] != "constraint_failed"]


def run_case(case: Case, rng: random.Random, stats: dict) -> None:
    module = module_of(case)
    lint, solver, config = lint_issues(module), solver_issues(module), config_issues(module)
    # (a) the three tools give one list
    assert lint == solver == config, (case.entries, lint, solver, config)
    assert bool(lint) == case.invalid, (case.entries, lint)
    if case.invalid:
        stats["invalid"] += 1
        stats["max_issues"] = max(stats["max_issues"], len(lint))
        if len(lint) > 1:
            stats["several_issues"] += 1
        return
    stats["valid"] += 1
    # (b) valid module: the evaluator decides
    names = [v.name for v in case.vars]
    space = list(itertools.product(*[v.members for v in case.vars]))
    accepted_all = []
    for combo in space:
        assignment = dict(zip(names, combo))
        accepted_all.append(all(holds(node, assignment) for node, _ in case.entries))
    expected_sat = any(accepted_all)
    result = check_structural(module)
    assert not getattr(result, "undecided", False), (case.entries, result)
    assert result.ok == expected_sat, (case.entries, result.ok, expected_sat)
    stats["sat" if expected_sat else "unsat"] += 1
    if expected_sat:
        stats["nontrivial"] += 0 < sum(accepted_all) < len(accepted_all)
        witness = _exact_witness(result.exact_assignment, case.vars)
        assert all(holds(node, witness) for node, _ in case.entries), (case.entries, witness)
        assert all(member(v, witness[v.name]) for v in case.vars)
    # the configuration checker accepts what the evaluator accepts, domain members written any way
    probes = [(dict(zip(names, combo)), ok) for combo, ok in zip(space, accepted_all)]
    if len(probes) > 24:
        probes = rng.sample(probes, 24)
    for var in case.vars:
        for bad in rng.sample(off_domain_values(var, rng), 2):
            base = dict(zip(names, rng.choice(space)))
            probes.append(({**base, var.name: bad}, False if not member(var, bad) else None))
    for values, expected in probes:
        if expected is None:
            expected = all(member(v, values[v.name]) for v in case.vars) and all(holds(n, values) for n, _ in case.entries)
        elif expected is not False or all(member(v, values[v.name]) for v in case.vars):
            expected = expected and all(member(v, values[v.name]) for v in case.vars)
        config = spelled_assignment(case, values, rng)
        report = validate_configuration(module, {"module_id": "m.t", "assignments": config})
        # a setting whose digits the digest cannot hold is refused, and by this rule alone
        inexact = {name for name, value in values.items() if not in_json_form(value)}
        refused = {str(i["path"]).split(".")[0] for i in report["domains"] if i["code"] == "assignment_number_inexact"}
        assert refused == inexact, (values, config, report)
        others = [i for i in report["domains"] + report["constraints"] if i["code"] != "assignment_number_inexact"]
        assert (not others) == expected, (case.entries, values, config, report, expected)
        assert report["ok"] == (expected and not inexact), (case.entries, values, config, report, expected)
        stats["inexact"] += bool(inexact)
    # the linter's domain check is the same membership: a literal outside its domain is reported
    by_name = {v.name: v for v in case.vars}
    outside = any(
        not member(by_name[name], value) for node, _ in case.entries for name, value in _literals(node)
    )
    domain_issues = [i for i in lint_module(module) if i["code"] == "constraint_value_out_of_domain"]
    assert bool(domain_issues) == outside, (case.entries, domain_issues, outside)


def _literals(node: tuple) -> list:
    return literal_values(node)


def _exact_witness(exact: dict, vars_: list) -> dict:
    def convert(value: Any) -> Any:
        if isinstance(value, (list, tuple)):
            return tuple(convert(v) for v in value)
        if isinstance(value, bool) or isinstance(value, Fraction):
            return value
        if isinstance(value, int):
            return Fraction(value)
        if isinstance(value, str):
            try:
                return Fraction(value)
            except ValueError:
                return value
        return value

    return {name: convert(value) for name, value in exact.items()}


def test_the_three_tools_agree_with_an_independent_evaluator_on_random_modules() -> None:
    rng = random.Random(SEED)
    stats = {"valid": 0, "invalid": 0, "sat": 0, "unsat": 0, "nontrivial": 0, "several_issues": 0, "max_issues": 0, "inexact": 0}
    for _ in range(MODULES):
        run_case(build_case(rng), rng, stats)
    print(f"property run: {MODULES} modules, {stats}")
    assert stats["valid"] + stats["invalid"] == MODULES
    # none of the classes is trivial
    assert stats["invalid"] >= 0.25 * MODULES and stats["valid"] >= 0.5 * MODULES
    assert stats["sat"] >= 0.25 * stats["valid"] and stats["unsat"] >= 0.15 * stats["valid"]
    assert stats["nontrivial"] >= 0.5 * stats["sat"]
    assert stats["inexact"] > 0
    assert stats["several_issues"] >= 0.2 * stats["invalid"]
