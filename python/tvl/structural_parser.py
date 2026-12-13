from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable, Sequence

from .model import literal_limit_violation

# Cap the recursive-descent nesting depth (parentheses / chained `not`). Each
# nesting level passes through ``unary()`` exactly once, and each level costs a
# handful of Python stack frames, so this bound keeps us safely under the
# interpreter recursion limit and turns a stack-exhausting RecursionError into a
# normal StructuralParseError. Real constraints nest only a few levels deep.
MAX_PARSE_DEPTH = 200

# Cap the total number of atoms/nesting-units in a single structural
# constraint, not just its nesting depth. `disjunction()`/`conjunction()`
# build a flat `and`/`or` chain via a `while` loop (no parser recursion), so a
# long LINEAR chain (e.g. `a and b and c and ...` thousands of terms) never
# trips MAX_PARSE_DEPTH — but it still produces a left-deep AST tuple, and
# `_to_nnf`/`_to_dnf` walk that AST *recursively*, so an unbounded chain still
# exhausts the stack post-parse. `unary()` is called exactly once per atom
# *and* once per NOT/paren nesting level, so counting total `unary()` calls
# bounds AST size regardless of whether growth comes from depth or breadth.
# Chosen well under the observed ~1000-term crash point (matches
# sys.getrecursionlimit()) for the same safety-margin reasons as
# MAX_PARSE_DEPTH.
MAX_PARSE_UNITS = 300

# Cap the number of DNF clauses. ``and``-of-``or``s expands as a Cartesian
# product (2^N from linear input), so bound the running clause count and raise
# before materializing an exponential blowup.
MAX_DNF_CLAUSES = 10000

# Identifiers follow the normative dotted-path grammar.  The tokenizer reads a wider
# word token (a hyphen followed by an alphanumeric continues it), so that ``gpt-4o`` is one
# token that can be refused with a message saying to quote it, instead of three tokens and
# a message about trailing input; enforce the grammar where a token denotes an identifier
# or a bare word.
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*\Z")


INVALID_STRUCTURAL_EXPRESSION = "invalid_structural_expression"


class StructuralParseError(ValueError):
    """Raised when a structural constraint cannot be parsed.

    ``code`` is the diagnostic code every tool reports for it (RFC 0015 section 2.7).
    """

    code = INVALID_STRUCTURAL_EXPRESSION

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


@dataclass(frozen=True)
class Literal:
    kind: str  # comparison, membership, interval
    ident: str
    operator: str
    values: Sequence[Any]  # token text; a tuple value is a tuple of (type, value) tokens
    value_types: Sequence[str] = ()
    negated: bool = False


@dataclass
class DNF:
    clauses: list[list[Literal]]


class _Token:
    __slots__ = ("type", "value")

    def __init__(self, typ: str, value: str) -> None:
        self.type = typ
        self.value = value

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"_Token({self.type!r}, {self.value!r})"


def parse_formula(text: str):
    """The syntax tree of one formula: the text is read alone, by this parser, and nowhere else."""
    return _Parser(_tokenize(text)).parse()


def implication(antecedent, consequent):
    """The tree of ``antecedent => consequent``, joined as parsed structures, never as text."""
    return ("=>", antecedent, consequent)


def formula_dnf(tree) -> DNF:
    """The sorted DNF of a syntax tree."""
    clauses: list[list[Literal]] = []
    for conjunction in _to_dnf(_to_nnf(tree)):
        literals = [_literal_from_ast(node) for node in conjunction]
        literals.sort(key=_literal_key)
        clauses.append(literals)
    clauses.sort(key=lambda lits: [_literal_key(lit) for lit in lits])
    return DNF(clauses=clauses)


def parse_expression(text: str) -> DNF:
    return formula_dnf(parse_formula(text))


def _literal_key(lit: Literal) -> tuple:
    # repr: a tuple value and a string value must still be orderable against each other.
    return (lit.ident, lit.operator, tuple(repr(value) for value in lit.values), lit.negated)


def clause_to_string(clause: Sequence[Literal]) -> str:
    if not clause:
        return "true"
    parts: list[str] = []
    for lit in clause:
        prefix = "not " if lit.negated else ""
        if lit.kind == "interval":
            parts.append(prefix + lit.operator)
        elif lit.kind == "membership":
            formatted_values = ",".join(
                _format_value(value_type, value)
                for value_type, value in zip(lit.value_types, lit.values)
            )
            parts.append(prefix + f"{lit.ident} in {{{formatted_values}}}")
        else:
            value_repr = _format_value(lit.value_types[0] if lit.value_types else "", lit.values[0])
            operator = "=" if lit.operator == "==" else lit.operator  # the spelling the parser reads back
            parts.append(prefix + f"{lit.ident} {operator} {value_repr}")
    return " and ".join(parts)


def canonical_dnf_string(dnf: DNF) -> str:
    return " or ".join(clause_to_string(clause) for clause in dnf.clauses)


def _format_value(token_type: str, value: Any) -> str:
    if token_type == "STRING":
        return repr(value)
    if token_type == "TUPLE_VAL":
        return "(" + ", ".join(_format_value(kind, item) for kind, item in value) + ")"
    return value


def _fixed_token(text: str, pos: int, ch: str) -> tuple[_Token, int] | None:
    if text.startswith("=>", pos):
        return _Token("IMPLIES", "=>"), pos + 2
    if text.startswith("<=", pos):
        return _Token("LE", "<="), pos + 2
    if text.startswith(">=", pos):
        return _Token("GE", ">="), pos + 2
    if text.startswith("==", pos):
        raise StructuralParseError("'==' is not an operator; use '=' for equality")
    if text.startswith("!=", pos):
        return _Token("NE", "!="), pos + 2
    if ch in "<>=":
        return _Token({"<": "LT", ">": "GT", "=": "EQ"}[ch], ch), pos + 1
    if ch in "{}[](),":
        mapping = {
            "{": "LBRACE",
            "}": "RBRACE",
            "[": "LBRACKET",
            "]": "RBRACKET",
            "(": "LPAREN",
            ")": "RPAREN",
            ",": "COMMA",
        }
        return _Token(mapping[ch], ch), pos + 1
    return None


def _quoted_token(text: str, pos: int, length: int, quote: str) -> tuple[_Token, int]:
    pos += 1
    chars: list[str] = []
    while pos < length:
        current = text[pos]
        if current == "\\":
            if pos + 1 >= length:
                raise StructuralParseError("Unterminated escape sequence in string literal")
            chars.append(text[pos + 1])
            pos += 2
            continue
        if current == quote:
            return _Token("STRING", "".join(chars)), pos + 1
        chars.append(current)
        pos += 1
    raise StructuralParseError("Unterminated string literal")


def _digit(ch: str) -> bool:
    return ch in "0123456789"


def _number_token(text: str, pos: int, length: int) -> tuple[_Token, int]:
    # ``-?[0-9]+(\.[0-9]+)?(e[+-]?[0-9]+)?`` (tvl.ebnf ``number``), nothing else: no leading ``+``,
    # no ``1.`` and no ``1e`` (RFC 0015 section 2.7). The exponent letter is a lowercase ``e``,
    # and the literal is bounded.
    start = pos
    if text[pos] == "-":
        pos += 1
    if pos >= length or not _digit(text[pos]):
        raise StructuralParseError(f"Malformed number at position {start}: {text[start:start + 10]!r}")
    while pos < length and _digit(text[pos]):
        pos += 1
    if pos < length and text[pos] == ".":
        if pos + 1 >= length or not _digit(text[pos + 1]):
            raise StructuralParseError(
                f"Malformed number {text[start:pos + 1]!r}: a decimal point needs digits after it"
            )
        pos += 1
        while pos < length and _digit(text[pos]):
            pos += 1
    if pos < length and text[pos] == "e":
        exponent = pos + 1
        if exponent < length and text[exponent] in "+-":
            exponent += 1
        if exponent >= length or not _digit(text[exponent]):
            raise StructuralParseError(f"Malformed number {text[start:exponent]!r}: an exponent needs digits")
        while exponent < length and _digit(text[exponent]):
            exponent += 1
        pos = exponent
    if pos < length and (text[pos].isalnum() or text[pos] in "_."):
        raise StructuralParseError(f"Malformed number {text[start:pos + 1]!r}")
    literal = text[start:pos]
    reason = literal_limit_violation(literal)
    if reason is not None:
        raise StructuralParseError(f"{reason[0].upper()}{reason[1:]}")
    return _Token("NUMBER", literal), pos


def _word_token(text: str, pos: int, length: int) -> tuple[_Token, int]:
    start = pos
    pos += 1
    # Normative Ident forbids hyphens (tvl.ebnf:252, tvl.schema.json:243);
    # alphanumerics, '_' and dotted-path '.' continue an identifier
    # (issue #51 — drop the previously-allowed mid-ident hyphen). A '-'
    # is still allowed to continue when directly followed by an
    # alphanumeric, so unquoted hyphenated barewords (e.g. gpt-4o)
    # keep lexing as one IDENT/value instead of splitting into
    # IDENT/NUMBER/IDENT — a trailing/standalone '-' still ends the
    # identifier and is rejected as before.
    while pos < length and (
        text[pos].isalnum()
        or text[pos] in "_."
        or (text[pos] == "-" and pos + 1 < length and text[pos + 1].isalnum())
    ):
        pos += 1
    ident = text[start:pos]
    lowered = ident.lower()
    # Keywords are exactly the lowercase spellings of tvl.ebnf: ``AND`` is an identifier.
    if ident in {"or", "and", "not", "in"}:
        mapping = {"or": "OR", "and": "AND", "not": "NOT", "in": "IN"}
        return _Token(mapping[ident], ident), pos
    if ident in {"true", "false"}:
        return _Token("BOOLEAN", ident), pos
    if ident in {"True", "False"}:
        raise StructuralParseError(f"{ident!r} is not a boolean literal; write '{lowered}'")
    return _Token("IDENT", ident), pos


def _next_token(text: str, pos: int, length: int, ch: str) -> tuple[_Token, int]:
    fixed = _fixed_token(text, pos, ch)
    if fixed is not None:
        return fixed
    if ch in "'\"":
        return _quoted_token(text, pos, length, ch)
    if _digit(ch) or (ch == "-" and pos + 1 < length and _digit(text[pos + 1])):
        return _number_token(text, pos, length)
    if ch.isalpha() or ch == "_":
        return _word_token(text, pos, length)
    raise StructuralParseError(f"Unexpected token starting at position {pos}: {text[pos:pos+10]!r}")


def _tokenize(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    pos = 0
    length = len(text)
    while pos < length:
        ch = text[pos]
        if ch.isspace():
            pos += 1
            continue
        token, pos = _next_token(text, pos, length, ch)
        tokens.append(token)
    tokens.append(_Token("EOF", ""))
    return tokens


class _Parser:
    def __init__(self, tokens: Iterable[_Token]) -> None:
        self.tokens = list(tokens)
        self.index = 0
        self.depth = 0
        # Total unary() calls across the whole parse. Unlike `depth`, this is
        # never decremented — it's a running total, not a current-nesting
        # counter. See MAX_PARSE_UNITS.
        self.units = 0

    def current(self) -> _Token:
        return self.tokens[self.index]

    def advance(self) -> _Token:
        token = self.tokens[self.index]
        self.index += 1
        return token

    def accept(self, *types: str) -> bool:
        if self.current().type in types:
            self.advance()
            return True
        return False

    def expect(self, typ: str) -> _Token:
        token = self.current()
        if token.type != typ:
            raise StructuralParseError(f"Expected {typ}, found {token.type}")
        return self.advance()

    def parse(self):
        expr = self.implication()
        if self.current().type != "EOF":
            raise StructuralParseError("Unexpected trailing input in structural constraint")
        return expr

    def implication(self):
        # ``a => b => c`` is ``a => (b => c)``: right-associative (tvl.ebnf, ``implication``).
        operands = [self.disjunction()]
        while self.accept("IMPLIES"):
            operands.append(self.disjunction())
        expr = operands[-1]
        for left in reversed(operands[:-1]):
            expr = ("=>", left, expr)
        return expr

    def disjunction(self):
        expr = self.conjunction()
        while self.accept("OR"):
            expr = ("or", expr, self.conjunction())
        return expr

    def conjunction(self):
        expr = self.unary()
        while self.accept("AND"):
            expr = ("and", expr, self.unary())
        return expr

    def unary(self):
        # Every level of `not` chaining and every parenthesised group recurses
        # through unary(); guard here to bound total nesting depth.
        self.depth += 1
        # Every atom *and* every NOT/paren level passes through unary() once,
        # so this also bounds flat `and`/`or` chains that never deepen
        # `self.depth` (see MAX_PARSE_UNITS above).
        self.units += 1
        if self.depth > MAX_PARSE_DEPTH:
            raise StructuralParseError(
                f"Structural constraint nesting too deep (>{MAX_PARSE_DEPTH})"
            )
        if self.units > MAX_PARSE_UNITS:
            raise StructuralParseError(
                f"Structural constraint too large (>{MAX_PARSE_UNITS} terms/nesting units)"
            )
        try:
            if self.accept("NOT"):
                # tvl.ebnf ``unary = [ "not" ] , ( atom | "(" , formula , ")" )``: one ``not`` only.
                if self.current().type == "NOT":
                    raise StructuralParseError("'not not' is not allowed; write 'not (not ...)'")
                return ("not", self.unary())
            if self.accept("LPAREN"):
                expr = self.implication()
                self.expect("RPAREN")
                return expr
            return self.atom()
        finally:
            self.depth -= 1

    def atom(self):
        tok = self.current()
        if tok.type == "NUMBER":
            return self.interval()
        if tok.type == "IDENT":
            return self.comparison_or_membership()
        raise StructuralParseError(f"Unexpected token {tok.type} in atom")

    def interval(self):
        left = self.expect("NUMBER").value
        op1 = self._expect_interval_op()
        ident = self.expect("IDENT").value
        self._validate_identifier(ident)
        op2 = self._expect_interval_op()
        right = self.expect("NUMBER").value
        return ("interval", ident, op1, op2, left, right)

    def comparison_or_membership(self):
        ident = self.expect("IDENT").value
        self._validate_identifier(ident)
        if self.accept("IN"):
            values = self.set_literal()
            return ("membership", ident, values)
        op_token = self.current()
        if op_token.type in {"EQ", "NE", "LE", "GE", "LT", "GT"}:
            op = self.advance().value
            if op_token.type in {"LE", "GE", "LT", "GT"} and self.current().type != "NUMBER":
                # tvl.ebnf ``comparison_atom = ident , (">=" | "<=" | ">" | "<") , number``.
                raise StructuralParseError(
                    f"'{op}' needs a number on the right (tvl.ebnf comparison_atom), "
                    f"found {self.current().type.lower()}"
                )
            value = self.value_token()
            # (op, value) is one payload element so every return here is a 3-tuple.
            return ("comparison", ident, (op, value))
        raise StructuralParseError(f"Expected comparison operator after identifier '{ident}'")

    @staticmethod
    def _validate_identifier(ident: str) -> None:
        if not _IDENT_RE.fullmatch(ident):
            raise StructuralParseError(
                f"Illegal identifier {ident!r}; identifiers must match "
                "[A-Za-z_][A-Za-z0-9_]*(?:\\.[A-Za-z_][A-Za-z0-9_]*)*."
            )

    def set_literal(self) -> list[tuple[str, str]]:
        # tvl.ebnf ``set_literal = "{" , constraint_value , { "," , constraint_value } , "}"``:
        # braces, and at least one value.
        self.expect("LBRACE")
        values: list[tuple[str, str]] = [self.value_token()]
        while self.accept("COMMA"):
            values.append(self.value_token())
        self.expect("RBRACE")
        return values

    def value_token(self, in_tuple: bool = False) -> tuple[str, Any]:
        tok = self.current()
        if tok.type == "IDENT" and in_tuple:
            raise StructuralParseError(
                f"{tok.value!r} inside a tuple must be quoted: a tuple holds numbers, strings, booleans and tuples"
            )
        if tok.type == "IDENT" and not _IDENT_RE.fullmatch(tok.value):
            raise StructuralParseError(
                f"{tok.value!r} is not a valid bare word (letters, digits and '_' only); quote it as a string"
            )
        if tok.type in {"NUMBER", "STRING", "BOOLEAN", "IDENT"}:
            value = tok.value
            self.advance()
            return tok.type, value
        if tok.type == "LPAREN":
            self.advance()
            items: list[tuple[str, Any]] = []
            while True:
                items.append(self.value_token(in_tuple=True))
                if self.accept("COMMA"):
                    continue
                self.expect("RPAREN")
                break
            # The tuple keeps the kind of every component (tvl.ebnf ``tuple_val``): nothing is
            # re-spelled as text and read back.
            return "TUPLE_VAL", tuple(items)
        raise StructuralParseError(f"Unexpected token {tok.type} in value")

    def _expect_interval_op(self) -> str:
        tok = self.current()
        if tok.type in {"LE", "LT"}:
            return self.advance().value
        raise StructuralParseError(f"Expected interval operator, found {tok.type}")


def _to_nnf(node):
    if isinstance(node, tuple):
        op = node[0]
        if op == "not":
            child = node[1]
            if isinstance(child, tuple):
                cop = child[0]
                if cop == "not":
                    return _to_nnf(child[1])
                if cop == "and":
                    return ("or", _to_nnf(("not", child[1])), _to_nnf(("not", child[2])))
                if cop == "or":
                    return ("and", _to_nnf(("not", child[1])), _to_nnf(("not", child[2])))
                if cop == "=>":
                    return _to_nnf(("and", child[1], ("not", child[2])))
            # Padded to 3 elements like the and/or nodes returned alongside it.
            return ("not_atom", child, None)
        if op == "=>":
            _, antecedent, consequent = node
            return ("or", _to_nnf(("not", antecedent)), _to_nnf(consequent))
        if op in {"and", "or"}:
            return (op, _to_nnf(node[1]), _to_nnf(node[2]))
    return node


def _to_dnf(node):
    if isinstance(node, tuple):
        op = node[0]
        if op == "and":
            left = _to_dnf(node[1])
            right = _to_dnf(node[2])
            # Check the product size before materializing it: `and`-of-`or`s
            # expands as a Cartesian product and grows 2^N from linear input.
            if len(left) * len(right) > MAX_DNF_CLAUSES:
                raise StructuralParseError(
                    "Structural constraint too complex: DNF expansion exceeds "
                    f"{MAX_DNF_CLAUSES} clauses"
                )
            product: list[list[tuple]] = []
            for left_clause in left:
                for r in right:
                    product.append(left_clause + r)
            return product
        if op == "or":
            combined = _to_dnf(node[1]) + _to_dnf(node[2])
            if len(combined) > MAX_DNF_CLAUSES:
                raise StructuralParseError(
                    "Structural constraint too complex: DNF expansion exceeds "
                    f"{MAX_DNF_CLAUSES} clauses"
                )
            return combined
        if op == "not_atom":
            return [[node]]
    return [[node]]


def _literal_from_ast(node) -> Literal:
    kind = node[0]
    if kind == "interval":
        _, ident, op1, op2, left, right = node
        canonical = f"{left}{op1}{ident}{op2}{right}"
        return Literal(kind="interval", ident=ident, operator=canonical, values=(left, right, op1, op2))
    if kind == "membership":
        _, ident, values = node
        if values:
            value_types, raw_values = zip(*values)
        else:
            value_types, raw_values = (), ()
        return Literal(
            kind="membership",
            ident=ident,
            operator="in",
            values=tuple(raw_values),
            value_types=tuple(value_types),
        )
    if kind == "comparison":
        _, ident, (op, value_info) = node
        value_type, value = value_info
        normalized_op = "==" if op == "=" else op
        return Literal(
            kind="comparison",
            ident=ident,
            operator=normalized_op,
            values=(value,),
            value_types=(value_type,),
        )
    if kind == "not_atom":
        literal = _literal_from_ast(node[1])
        return Literal(
            kind=literal.kind,
            ident=literal.ident,
            operator=literal.operator,
            values=literal.values,
            value_types=literal.value_types,
            negated=not literal.negated,
        )
    raise StructuralParseError(f"Unsupported AST node: {node}")
