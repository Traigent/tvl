"""CLI for tvl-compose: Flatten overlay files into valid TVL 1.0 modules.

Usage:
    tvl-compose overlay.yml -o output.tvl.yml
    tvl-compose overlay.yml --validate  # compose and validate in one step
"""

import argparse
import copy
import json
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import yaml

from tvl.model import ExactLiteralLimitError, exact_number_or_none

from tvl_tools.cli_utils import (
    add_common_args,
    add_version_arg,
    get_format,
    handle_error,
    load_tvl_yaml,
    print_output,
)

_MAX_OVERLAY_CHAIN_DEPTH = 64


def _exact(value: Any) -> Optional[Fraction]:
    """The exact rational of a number read from a file (the shared exact reader), else None.

    Numbers are never compared as binary64: ``9007199254740993`` and ``9007199254740992`` are two values, and a
    decimal keeps the exact value of the text it was written with.
    """
    if isinstance(value, (bool, str)):
        return None
    try:
        return exact_number_or_none(value)
    except ExactLiteralLimitError:
        return None


def _less(left: Any, right: Any) -> bool:
    """``left < right`` by exact value; values that are not numbers compare as they always did."""
    a, b = _exact(left), _exact(right)
    return a < b if a is not None and b is not None else left < right


def _greater(left: Any, right: Any) -> bool:
    """``left > right`` by exact value; values that are not numbers compare as they always did."""
    a, b = _exact(left), _exact(right)
    return a > b if a is not None and b is not None else left > right


def _resolve_base_path(overlay_path: Path, base_ref: str, overlay_root: Path) -> Path:
    """Resolve a relative base path without leaving the initial overlay root."""
    if not isinstance(base_ref, str):
        raise TypeError("Overlay 'extends' must be a relative path string")

    reference_path = Path(base_ref)
    if reference_path.is_absolute():
        raise ValueError("Overlay 'extends' must be a relative path")

    base_path = (overlay_path.parent / reference_path).resolve()
    try:
        base_path.relative_to(overlay_root)
    except ValueError as exc:
        raise ValueError(
            "Overlay 'extends' path must stay within the overlay root"
        ) from exc
    return base_path


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Deep merge override into base, with override taking precedence."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        elif (
            key in result and isinstance(result[key], list) and isinstance(value, list)
        ):
            # Only TVAR lists are merged by name. Other lists, such as enum domains
            # or numeric ranges, should be replaced by the overlay value.
            if key == "tvars":
                result[key] = _merge_tvar_lists(result[key], value)
            else:
                result[key] = copy.deepcopy(value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _merge_tvar_lists(base_tvars: list[dict], override_tvars: list[dict]) -> list[dict]:
    """Merge TVAR lists by name, with overrides taking precedence."""
    result = copy.deepcopy(base_tvars)
    base_by_name = {t.get("name"): i for i, t in enumerate(result)}

    for override_tvar in override_tvars:
        name = override_tvar.get("name")
        if name and name in base_by_name:
            # Merge into existing TVAR
            idx = base_by_name[name]
            result[idx] = _deep_merge(result[idx], override_tvar)
        else:
            # This is an error - can't add new TVARs in overlay
            raise ValueError(
                f"Cannot add new TVAR '{name}' in overlay. Overlays can only narrow existing TVARs."
            )

    return result


def _norm_text(text: Any) -> str:
    """Collapse whitespace OUTSIDE quoted literals only.

    Collapsing inside a literal makes `x = "hipaa  strict"` and `x = "hipaa strict"`
    collide, which would let an overlay satisfy retention with a decoy clause while
    silently dropping the real guard.
    """
    s = str(text)
    out, buf, quote, escaped = [], [], None, False
    for ch in s:
        if quote:
            buf.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                out.append("".join(buf))
                buf, quote = [], None
        elif ch in ("'", '"'):
            out.append(" ".join("".join(buf).split()) if buf else "")
            buf, quote = [ch], ch
        else:
            buf.append(ch)
    if quote:  # unterminated quote: fall back to the raw remainder
        out.append("".join(buf))
    elif buf:
        out.append(" ".join("".join(buf).split()))
    joined = "".join(out)
    # Normalise the seams left by segment-wise collapsing.
    return " ".join(joined.split(" ")).strip()


def _clause_text(clause: Any) -> str:
    """A clause as a message shows it: ``expr``, ``when => then``, or the clause's JSON, whitespace collapsed."""
    if isinstance(clause, dict):
        if "expr" in clause:
            return _norm_text(clause["expr"])
        if "when" in clause or "then" in clause:
            return f"{_norm_text(clause.get('when'))} => {_norm_text(clause.get('then'))}"
        return _norm_text(json.dumps(clause, sort_keys=True))
    return _norm_text(clause)


def _structure(node: Any) -> Any:
    """A hashable, order-free-where-the-meaning-is-order-free form of a parsed formula (a set literal is a set)."""
    if isinstance(node, list):
        return tuple(sorted({_structure(item) for item in node}, key=repr))
    if isinstance(node, tuple):
        return tuple(_structure(item) for item in node)
    return node


def _formula_structure(text: Any) -> Any:
    """The parsed structure of a formula, or None when the text is not a formula the grammar accepts."""
    from tvl.structural_parser import StructuralParseError, parse_formula

    if not isinstance(text, str):
        return None
    try:
        return _structure(parse_formula(text))
    except (StructuralParseError, RecursionError):
        return None


def _clause_key(clause: Any) -> tuple:
    """Identity of a constraint clause: the structure of its parsed formula, never its joined text.

    ``{expr: "a => b"}`` and ``{when: "a", then: "b"}`` are one clause. ``{when: "a => b", then: "c"}`` is not
    ``{expr: "a => b => c"}`` (``(a => b) => c`` against ``a => (b => c)``), however alike the text reads. A clause the
    grammar does not accept (a derived clause, a malformed one) is retained by its collapsed text, which can only
    match a clause written the same way.
    """
    if isinstance(clause, dict) and ("when" in clause or "then" in clause) and "expr" not in clause:
        when, then = _formula_structure(clause.get("when")), _formula_structure(clause.get("then"))
        if when is not None and then is not None:
            return ("formula", ("=>", when, then))
    elif isinstance(clause, dict) and "expr" in clause:
        formula = _formula_structure(clause["expr"])
        if formula is not None:
            return ("formula", formula)
    elif not isinstance(clause, dict):
        formula = _formula_structure(clause)
        if formula is not None:
            return ("formula", formula)
    return ("text", _clause_text(clause))


def _as_bound(clause: Any) -> Optional[tuple]:
    """Parse a simple ``<terms> <op> <number>`` derived clause into ``(terms, op, value)``.

    A derived clause is read by the operational check's own reader (``tvl.operational``), so the overlay and the
    check agree on what a clause says: ``1e2`` and ``100`` are one number, and ``x + y`` and ``y + x`` one left-hand
    side. Only a clause of that reader's ``LinExpr <, <=, >, >= number`` shape is recognised; anything else returns
    None and falls back to exact retention, which is the safe default.
    """
    from tvl.operational import _parse_derived_expression

    text = clause.get("require") if isinstance(clause, dict) else clause
    if not isinstance(text, str):
        return None
    terms, op, value, _legacy = _parse_derived_expression(text)
    if terms is None or op not in {">=", ">", "<=", "<"}:
        return None
    return (tuple(sorted(terms, key=lambda term: (term[1], term[0]))), op, value)


def _tightens(base_bound: tuple, comp_bound: tuple) -> bool:
    """Whether comp_bound is at least as strict as base_bound on the same symbol.

    A lower bound (``>=``/``>``) tightens as the number RISES; an upper bound
    (``<=``/``<``) tightens as it FALLS. Mixed operator families are not comparable.
    """
    b_lhs, b_op, b_val = base_bound
    c_lhs, c_op, c_val = comp_bound
    if b_lhs != c_lhs:
        return False
    lower = {">=", ">"}
    upper = {"<=", "<"}
    if b_op in lower and c_op in lower:
        return _same_family_tightens(c_val > b_val, b_val, c_val, b_op, c_op, ">")
    if b_op in upper and c_op in upper:
        return _same_family_tightens(c_val < b_val, b_val, c_val, b_op, c_op, "<")
    return False


def _same_family_tightens(
    moved_stricter: bool, b_val: Any, c_val: Any, b_op: str, c_op: str, strict_op: str
) -> bool:
    """Tightening within one bound family, given whether the number moved stricter.

    Strictness matters at EQUAL values: `x > 3000` admits fewer values than
    `x >= 3000`, so replacing `>` with `>=` at the same number is a WIDENING even
    though the number did not move. `>` may replace `>=`, never the reverse (and
    likewise `<` may replace `<=`).
    """
    if moved_stricter:
        return True
    return c_val == b_val and (b_op == c_op or c_op == strict_op)


def _band_interval(band: Any) -> Optional[tuple]:
    """Normalise a band target to exact ``(low, high)``, or None if not comparable.

    The schema permits both ``target: [low, high]`` and ``target: {center, tol}``, and
    promotion reads both. Comparing only the list form silently let the dict form widen.
    The two forms are compared as exact rationals, so ``{center: 0.3, tol: 0.2}`` is exactly ``[0.1, 0.5]``.
    """
    if not isinstance(band, dict):
        return None
    target = band.get("target")
    if isinstance(target, list) and len(target) == 2:
        low, high = _exact(target[0]), _exact(target[1])
        return (low, high) if low is not None and high is not None else None
    if isinstance(target, dict):
        center, tol = _exact(target.get("center")), _exact(target.get("tol"))
        if center is not None and tol is not None:
            return (center - tol, center + tol)
    return None


def _validate_safety_narrowing(
    base: dict[str, Any],
    composed: dict[str, Any],
    waives: Optional[list[Any]] = None,
) -> list[str]:
    """Validate that an overlay does not weaken the base's safety posture.

    TVAR domains and exploration budgets are covered by ``_validate_narrowing``. This
    covers the parts that actually express safety, which an overlay could previously
    delete outright:

    * ``promotion_policy.chance_constraints`` - may be tightened, never loosened, and a
      named constraint may not disappear. ``threshold`` is an upper bound on a violation
      rate, so it may only DECREASE; ``confidence`` may only INCREASE.
    * ``objectives`` - may not be dropped, and ``direction`` may not flip.
    * ``constraints.structural`` and ``constraints.derived`` - clauses may not be dropped
      unless explicitly waived (see below).

    Waivers exist because a legitimate narrowing can FORCE the removal of an inherited
    clause: narrowing ``temperature`` to ``[0.0, 0.3]`` makes an inherited
    ``when: temperature > 0.7`` guard a hard lint error, so the clause must go. Without a
    waiver mechanism this checker would reject valid overlays. A waiver does not assert
    the clause is harmless - it records that a human decided to drop it and why, which is
    the difference between a declared removal and a silent one. It is deliberately NOT a
    proof of vacuity; verifying that would require the structural SAT solver, and a
    waiver that silently passed a non-vacuous clause would be worse than none.

    Args:
        base: The base module, before overrides were applied.
        composed: The merged module.
        waives: ``_tvl_overlay.waives`` entries, each ``{clause: str, reason: str}``.

    Returns:
        A list of human-readable errors; empty when the overlay only tightens.
    """
    waived, errors = _parse_waivers(waives)
    errors.extend(_chance_constraint_errors(base, composed))
    errors.extend(_objective_errors(base, composed))
    errors.extend(_dropped_clause_errors(base, composed, waived))
    errors.extend(_stale_waiver_errors(base, waived))
    return errors


def _parse_waivers(waives: Optional[list[Any]]) -> tuple[dict[tuple, tuple[str, str]], list[str]]:
    """Map each well-formed waiver's clause key to (its text, its reason); report malformed ones."""
    errors: list[str] = []
    waived: dict[tuple, tuple[str, str]] = {}
    for entry in waives or []:
        if isinstance(entry, dict):
            clause, reason = entry.get("clause"), entry.get("reason")
        else:
            clause, reason = entry, None
        if not clause:
            errors.append("waives entry is missing 'clause'")
            continue
        if not reason:
            errors.append(
                f"waives entry for {_clause_text(clause)!r} is missing 'reason'. "
                "A waiver must say why the clause was dropped."
            )
            continue
        waived[_clause_key(clause)] = (_clause_text(clause), reason)
    return waived, errors


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float))


def _show(value: Fraction) -> str:
    """An exact rational as its decimal text (``0.1``, ``2.0``), or ``p/q`` when it has none."""
    from tvl.model import exact_to_str

    text = exact_to_str(value)
    return text + ".0" if "." not in text and "/" not in text else text


def _chance_constraints_by_name(policy: dict[str, Any]) -> dict[str, dict[str, Any]]:
    items = (policy or {}).get("chance_constraints") or []
    return {c.get("name"): c for c in items if isinstance(c, dict) and c.get("name")}


def _chance_constraint_errors(base: dict[str, Any], composed: dict[str, Any]) -> list[str]:
    """Chance constraints may be tightened, never loosened or dropped."""
    errors: list[str] = []
    base_cc = _chance_constraints_by_name(base.get("promotion_policy") or {})
    comp_cc = _chance_constraints_by_name(composed.get("promotion_policy") or {})

    for name, bc in base_cc.items():
        cc = comp_cc.get(name)
        if cc is None:
            errors.append(
                f"chance_constraint '{name}': removed in overlay (not allowed). "
                "Overlays may tighten a safety constraint, never drop it."
            )
            continue
        errors.extend(_chance_constraint_loosening_errors(name, bc, cc))
    return errors


def _chance_constraint_loosening_errors(name: Any, bc: dict[str, Any], cc: dict[str, Any]) -> list[str]:
    """``threshold`` bounds a violation rate (may only fall); ``confidence`` may only rise."""
    errors: list[str] = []
    b_thr, c_thr = bc.get("threshold"), cc.get("threshold")
    if _is_number(b_thr) and _is_number(c_thr) and _greater(c_thr, b_thr):
        errors.append(
            f"chance_constraint '{name}': cannot raise threshold from {b_thr} to {c_thr} "
            "(threshold bounds a violation rate; raising it permits more violations)"
        )
    b_conf, c_conf = bc.get("confidence"), cc.get("confidence")
    if _is_number(b_conf) and _is_number(c_conf) and _less(c_conf, b_conf):
        errors.append(
            f"chance_constraint '{name}': cannot lower confidence from {b_conf} to {c_conf} "
            "(lower confidence is a weaker claim)"
        )
    return errors


def _objective_errors(base: dict[str, Any], composed: dict[str, Any]) -> list[str]:
    """Objectives may not be dropped, flip direction, change kind, or widen a band."""
    errors: list[str] = []
    base_obj = {o.get("name"): o for o in (base.get("objectives") or []) if isinstance(o, dict)}
    comp_obj = {o.get("name"): o for o in (composed.get("objectives") or []) if isinstance(o, dict)}

    for name, bo in base_obj.items():
        co = comp_obj.get(name)
        if co is None:
            errors.append(f"objective '{name}': removed in overlay (not allowed)")
            continue
        errors.extend(_objective_direction_errors(name, bo, co))
        if bo.get("band") is not None:
            errors.extend(_objective_band_errors(name, bo.get("band"), co.get("band"), _policy_alpha(base), _policy_alpha(composed)))
    return errors


def _objective_direction_errors(name: Any, bo: dict[str, Any], co: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if bo.get("direction") and co.get("direction") and bo["direction"] != co["direction"]:
        errors.append(
            f"objective '{name}': cannot change direction from "
            f"'{bo['direction']}' to '{co['direction']}'"
        )
    # KIND INVARIANCE. A standard directional objective and a banded one are different
    # gates. Swapping a directional objective for a banded one of the same name keeps
    # the name-retention check happy while silently deleting the non-inferiority test,
    # and the direction check never fires because the replacement has no `direction`.
    if bo.get("direction") and not bo.get("band"):
        if co.get("band"):
            errors.append(
                f"objective '{name}': cannot convert a directional objective into a "
                "banded one (that removes the non-inferiority test)"
            )
        elif not co.get("direction"):
            errors.append(
                f"objective '{name}': cannot drop 'direction' from a directional objective"
            )
    return errors


def _objective_band_errors(name: Any, b_band: Any, c_band: Any, b_policy_alpha: Any = None, c_policy_alpha: Any = None) -> list[str]:
    """A band's target interval is a gate input (promotion.py reads it).

    Widening it loosens the gate exactly as raising a threshold would. Both the
    [low, high] and {center, tol} forms are legal per the schema, so both are
    normalised before comparison -- comparing only list/list let the dict form
    through untouched.
    """
    if c_band is None:
        return [f"objective '{name}': cannot remove its band"]
    errors: list[str] = []
    b_iv, c_iv = _band_interval(b_band), _band_interval(c_band)
    if b_iv is None or c_iv is None:
        # Fail closed: an uncomparable band cannot be shown not to widen.
        errors.append(
            f"objective '{name}': band target is missing or not comparable "
            f"(base={(b_band or {}).get('target')!r}, "
            f"composed={(c_band or {}).get('target')!r}); "
            "cannot verify it was not widened"
        )
    elif c_iv[0] < b_iv[0] or c_iv[1] > b_iv[1]:
        errors.append(
            f"objective '{name}': cannot widen band from "
            f"[{_show(b_iv[0])}, {_show(b_iv[1])}] to [{_show(c_iv[0])}, {_show(c_iv[1])}]"
        )
    errors.extend(_band_alpha_errors(name, b_band, c_band, b_policy_alpha, c_policy_alpha))
    return errors


def _policy_alpha(module: dict[str, Any]) -> Any:
    return (module.get("promotion_policy") or {}).get("alpha")


def _band_alpha_errors(name: Any, b_band: Any, c_band: Any, b_policy_alpha: Any = None, c_policy_alpha: Any = None) -> list[str]:
    """A band without its own ``alpha`` inherits the ``promotion_policy.alpha`` of its document, so the effective
    alpha of each side is compared: an overlay that only raises the policy alpha loosens every inheriting band."""
    b_alpha = b_band.get("alpha", b_policy_alpha)
    c_alpha = c_band.get("alpha", c_policy_alpha)
    if _is_number(b_alpha) and _is_number(c_alpha) and _greater(c_alpha, b_alpha):
        return [
            f"objective '{name}': cannot raise band alpha from {b_alpha} to "
            f"{c_alpha} (a larger alpha makes the equivalence test easier to pass)"
        ]
    return []


def _dropped_clause_errors(
    base: dict[str, Any], composed: dict[str, Any], waived: dict[tuple, tuple[str, str]]
) -> list[str]:
    """Structural and derived clauses may not be dropped unless waived or tightened."""
    errors: list[str] = []
    for kind in ("structural", "derived"):
        errors.extend(_dropped_clause_errors_of_kind(kind, base, composed, waived))
    return errors


def _dropped_clause_errors_of_kind(
    kind: str, base: dict[str, Any], composed: dict[str, Any], waived: dict[tuple, tuple[str, str]]
) -> list[str]:
    errors: list[str] = []
    base_clauses = _clauses_of_kind(base, kind)
    comp_clauses = _clauses_of_kind(composed, kind)
    comp_keys = {_clause_key(c) for c in comp_clauses}
    comp_bounds = [b for b in (_as_bound(c) for c in comp_clauses) if b]

    for clause in base_clauses:
        key = _clause_key(clause)
        if key in comp_keys or key in waived:
            continue
        # A clause REPLACED by a strictly tighter bound on the same symbol has been
        # hardened, not dropped: `env.context.n >= 3000` -> `>= 5990` is exactly what
        # a stricter profile should do, and demanding the looser clause be restated
        # alongside it would be nonsense.
        if _replaced_by_tighter_bound(clause, comp_bounds):
            continue
        errors.append(
            f"constraints.{kind}: clause {_clause_text(clause)!r} was dropped by the overlay. "
            "If the narrowed domains make it vacuous, declare it under "
            "_tvl_overlay.waives with a reason"
            + (
                " (a derived clause is waived by its JSON mapping, as quoted here, "
                "for example '{\"require\": \"env.context.cost <= 10\"}')"
                if kind == "derived"
                else ""
            )
            + "; otherwise restate it"
            + (" (or replace it with a strictly tighter bound on the same symbol)" if kind == "derived" else "")
            + "."
        )
    return errors


def _clauses_of_kind(module: dict[str, Any], kind: str) -> list[Any]:
    return ((module.get("constraints") or {}).get(kind)) or []


def _replaced_by_tighter_bound(clause: Any, comp_bounds: list[tuple]) -> bool:
    base_bound = _as_bound(clause)
    return bool(base_bound) and any(_tightens(base_bound, cb) for cb in comp_bounds)


def _stale_waiver_errors(base: dict[str, Any], waived: dict[tuple, tuple[str, str]]) -> list[str]:
    unused = sorted(set(waived) - {_clause_key(c) for c in _all_base_clauses(base)})
    return [
        f"waives entry {waived[key][0]!r} does not match any clause in the base module "
        "(stale waiver, or the clause text drifted)"
        for key in unused
    ]


def _all_base_clauses(base: dict[str, Any]) -> list[Any]:
    """Every structural and derived clause declared by the base module."""
    constraints = base.get("constraints") or {}
    return list(constraints.get("structural") or []) + list(constraints.get("derived") or [])


def _validate_narrowing(base: dict[str, Any], composed: dict[str, Any]) -> list[str]:
    """Validate that the composed spec only narrows (doesn't widen) the base."""
    errors = []

    # Check TVARs
    base_tvars = {t["name"]: t for t in base.get("tvars", [])}
    composed_tvars = {t["name"]: t for t in composed.get("tvars", [])}

    for name, composed_tvar in composed_tvars.items():
        if name not in base_tvars:
            errors.append(f"TVAR '{name}' added in overlay (not allowed)")
            continue

        base_tvar = base_tvars[name]
        base_domain = base_tvar.get("domain")
        composed_domain = composed_tvar.get("domain")
        errors.extend(_domain_widenings(name, base_domain, composed_domain, base_tvar.get("type")))

    errors.extend(_budget_increases(base, composed))
    return errors


def _domain_widenings(
    name: Any, base_domain: Any, composed_domain: Any, declared_type: Any = None
) -> list[str]:
    """Errors for a TVAR whose overlay domain adds enum values or widens a range."""
    errors = []

    # Check enum domains. ``[v, ...]`` and ``{set: [v, ...]}`` denote the same finite set
    # (formal semantics Definition 3.6), so both spellings are checked, in any combination.
    base_values, composed_values = _set_domain_values(base_domain), _set_domain_values(composed_domain)
    if base_values is not None and composed_values is not None:
        errors.extend(_enum_additions(name, base_values, composed_values, declared_type))

    # Check range domains
    if isinstance(base_domain, dict) and isinstance(composed_domain, dict):
        if "range" in base_domain and "range" in composed_domain:
            errors.extend(_range_widenings(name, base_domain["range"], composed_domain["range"]))
    return errors


def _set_domain_values(domain: Any) -> list[Any] | None:
    """The values of a finite-set domain (a bare list or ``{set: [...]}``), else None."""
    if isinstance(domain, list):
        return domain
    if isinstance(domain, dict) and isinstance(domain.get("set"), list):
        return domain["set"]
    return None


def _enum_additions(
    name: Any, base_domain: list[Any], composed_domain: list[Any], declared_type: Any = None
) -> list[str]:
    text_is_lexical = _is_text_type(declared_type)
    base_keys = {_value_key(v, text_is_lexical) for v in base_domain}
    # Values compare by meaning (a number as its exact rational: 0.0 and -0.0 are one value),
    # but are reported as the text the overlay wrote.
    added = {str(v) for v in composed_domain if _value_key(v, text_is_lexical) not in base_keys}
    if added:
        return [f"TVAR '{name}': cannot add values {added} in overlay"]
    return []


def _is_text_type(declared_type: Any) -> bool:
    """True when the declared element type is not numeric (``enum[str]`` and the like)."""
    text = str(declared_type or "").strip().lower()
    return bool(text) and text not in {"int", "float", "enum[int]", "enum[float]"}


def _value_key(value: Any, text_is_lexical: bool = False) -> Any:
    """Identity of a domain value: real numbers by exact value, everything else by its text.

    Under a text type (``enum[str]``) a string is only its own spelling: ``"01"`` is not
    ``"1"``. Otherwise numeric text keeps the loose identity the check always had
    (``"1"`` is ``1``), which tolerates a domain written with quoted numbers.
    """
    from tvl.model import ExactLiteralLimitError, exact_number_or_none

    is_real = isinstance(value, (int, float)) and not isinstance(value, bool)
    if is_real or (isinstance(value, str) and not text_is_lexical):
        try:
            exact = exact_number_or_none(value)
        except ExactLiteralLimitError:
            exact = None
        if exact is not None:
            return ("n", exact)
    return ("s", str(value))


def _range_widenings(name: Any, base_range: Any, composed_range: Any) -> list[str]:
    errors = []
    if _less(composed_range[0], base_range[0]):
        errors.append(
            f"TVAR '{name}': cannot widen range minimum from {base_range[0]} to {composed_range[0]}"
        )
    if _greater(composed_range[1], base_range[1]):
        errors.append(
            f"TVAR '{name}': cannot widen range maximum from {base_range[1]} to {composed_range[1]}"
        )
    return errors


def _budget_increases(base: dict[str, Any], composed: dict[str, Any]) -> list[str]:
    """Budgets can only decrease."""
    errors = []
    base_budgets = base.get("exploration", {}).get("budgets", {})
    composed_budgets = composed.get("exploration", {}).get("budgets", {})

    for key in ["max_trials", "max_spend_usd", "max_wallclock_s"]:
        if key in base_budgets and key in composed_budgets:
            if _greater(composed_budgets[key], base_budgets[key]):
                errors.append(
                    f"Budget '{key}': cannot increase from {base_budgets[key]} to {composed_budgets[key]}"
                )
    return errors


def _format_cycle_path(path: Path, overlay_root: Path) -> str:
    """Render a canonical overlay path relative to the composition root."""
    return path.relative_to(overlay_root).as_posix()


def _check_resolution_chain(
    overlay_path: Path, overlay_root: Path, resolution_chain: list[Path]
) -> None:
    """Reject an overlay that closes a cycle or exceeds the chain depth limit."""
    if overlay_path in resolution_chain:
        cycle_start = resolution_chain.index(overlay_path)
        cycle = resolution_chain[cycle_start:] + [overlay_path]
        rendered_cycle = " -> ".join(
            _format_cycle_path(path, overlay_root) for path in cycle
        )
        raise ValueError(f"Overlay extends cycle detected: {rendered_cycle}")
    if len(resolution_chain) >= _MAX_OVERLAY_CHAIN_DEPTH:
        raise ValueError(
            f"Overlay extends chain exceeds maximum depth of {_MAX_OVERLAY_CHAIN_DEPTH}"
        )


def _load_overlay(overlay_path: Path) -> tuple[dict[str, Any], Any, Any]:
    """Load an overlay file; return ``(overlay, overlay_meta, extends)``."""
    overlay = load_tvl_yaml(overlay_path)

    if not isinstance(overlay, dict):
        raise TypeError("Overlay must be a YAML mapping")

    # Check for overlay marker
    overlay_meta = overlay.get("_tvl_overlay")
    if not overlay_meta:
        raise ValueError("File is not a TVL overlay (missing _tvl_overlay key)")

    extends = overlay_meta.get("extends")
    if not extends:
        raise ValueError("Overlay must specify 'extends' in _tvl_overlay")
    return overlay, overlay_meta, extends


def _compose(
    overlay_path: Path,
    validate_narrowing: bool,
    overlay_root: Path,
    resolution_chain: list[Path],
    packs: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Compose an overlay while enforcing its path and recursion boundaries.

    ``packs`` are the validated packs given to the command; they vouch for floor-only monitors carried in the files.
    """
    _check_resolution_chain(overlay_path, overlay_root, resolution_chain)
    overlay, overlay_meta, extends = _load_overlay(overlay_path)

    # Load base module
    base_path = _resolve_base_path(overlay_path, extends, overlay_root)
    base = load_tvl_yaml(base_path)

    if not isinstance(base, dict):
        raise TypeError(f"Base module {base_path} must be a YAML mapping")

    # Recursively resolve if base is also an overlay.
    #
    # EVERY EDGE OF THE CHAIN IS VALIDATED, not just the outermost one. Resolving an
    # intermediate overlay with validation off lets a chain launder any weakening:
    # `final -> weaken -> base` would check `final` against the ALREADY-WEAKENED `weaken`,
    # which trivially passes, so one extra pass-through file defeated every rule below.
    # Confirmed as a working bypass before this was changed.
    if "_tvl_overlay" in base:
        base = _compose(
            base_path,
            validate_narrowing=validate_narrowing,
            overlay_root=overlay_root,
            resolution_chain=resolution_chain + [overlay_path],
            packs=packs,
        )

    # Get overrides
    overrides = overlay.get("overrides", {})

    # Compose by merging
    composed = _deep_merge(base, overrides)

    # Remove overlay-specific keys from output
    composed.pop("_tvl_overlay", None)

    # RFC 0003 §9.1: runtime checks always run (even under --no-validate)
    if any(k in base or k in overrides for k in ("requirements", "monitors", "responses")):
        from tvl.runtime import compose_runtime_documents
        from tvl.runtime_compose import floor_records

        rt_composed, _ = compose_runtime_documents(
            base, composed, operation="overlay", floor_provenance=floor_records([base, composed], packs))
        for k in ("requirements", "monitors", "responses"):
            if k in rt_composed:
                composed[k] = rt_composed[k]

    # Validate narrowing if requested
    if validate_narrowing:
        errors = _validate_narrowing(base, composed)
        errors += _validate_safety_narrowing(base, composed, overlay_meta.get("waives"))
        if errors:
            raise ValueError("Overlay validation failed:\n  " + "\n  ".join(errors))

    return composed


def compose(
    overlay_path: Path, validate_narrowing: bool = True, packs: Sequence[Mapping[str, Any]] = ()
) -> dict[str, Any]:
    """Compose an overlay file into a valid TVL 1.0 module.

    The initial overlay's directory is the composition root. Every ``extends``
    reference must resolve inside it, including references in nested overlays.
    """
    resolved_overlay_path = overlay_path.resolve()
    return _compose(
        resolved_overlay_path,
        validate_narrowing=validate_narrowing,
        overlay_root=resolved_overlay_path.parent,
        resolution_chain=[],
        packs=packs,
    )


def text_renderer(data: dict[str, Any]) -> None:
    """Render compose result as text."""
    if data.get("ok"):
        if data.get("output_file"):
            print(f"Composed: {data['output_file']}")
        else:
            # Print the composed YAML to stdout
            print(
                yaml.dump(data["composed"], default_flow_style=False, sort_keys=False)
            )
    elif data.get("validation") and not data["validation"]["ok"]:
        # Validation failure: surface the issues on stderr
        print("Validation failed:", file=sys.stderr)
        for issue in data["validation"]["issues"]:
            print(f"  {issue}", file=sys.stderr)
    else:
        print(f"Error: {data.get('error')}", file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compose TVL overlay files into valid TVL modules",
    )
    add_version_arg(parser)
    parser.add_argument("file", type=Path, help="Path to overlay or module YAML file")
    parser.add_argument(
        "--pack",
        action="append",
        type=Path,
        default=[],
        help=(
            "Path to tvl_pack YAML file(s) to compose as organisation floors. A floor is enforced against the "
            "packs given to this command: a module file carries no floor record, so give the same packs to every "
            "step that composes, and to the last step before tvl-compile-runtime or the promotion gate"
        ),
    )
    parser.add_argument(
        "--meet",
        type=Path,
        default=None,
        help=(
            "Path to another module or pack YAML file for raw meet without a candidate. When either file is a "
            "pack, a monitor it matches keeps the pack's min_samples; a plain module file carries no floor record"
        ),
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Output file path (default: stdout)",
    )
    parser.add_argument(
        "--no-validate",
        action="store_true",
        help="Skip legacy narrowing validation",
    )
    parser.add_argument(
        "--validate",
        action="store_true",
        help="Also run tvl-validate on the composed output",
    )
    add_common_args(parser)
    args = parser.parse_args()

    try:
        from tvl.runtime import compose_runtime_documents
        from tvl.runtime_compose import floor_records, validate_packs

        # One order for every path (RFC 0015 section 2.5): the packs are read and validated first, then the floor
        # records are rebuilt from them wherever a file carries a floor-only monitor, then files are composed.
        pack_docs = []
        for pack_path in args.pack:
            pack_doc = load_tvl_yaml(pack_path)
            if not isinstance(pack_doc, dict):
                raise TypeError(f"Pack file {pack_path} must be a YAML mapping")
            pack_docs.append(pack_doc)
        validate_packs(pack_docs)

        raw_doc = load_tvl_yaml(args.file)
        if not isinstance(raw_doc, dict):
            raise TypeError("Input file must be a YAML mapping")

        if "_tvl_overlay" in raw_doc:
            composed = compose(args.file, validate_narrowing=not args.no_validate, packs=pack_docs)
        elif args.pack or args.meet is not None:
            composed = copy.deepcopy(raw_doc)
        else:
            composed = compose(args.file, validate_narrowing=not args.no_validate, packs=pack_docs)

        # A meet comes first, so that no operand's order or earlier packs shape it; every pack given to the command is
        # then composed into the result, which is how the result is checked against it (RFC 0015 sections 2.5 and 2.8):
        # the command either returns a module that satisfies every pack or refuses with the pack's own code.
        enforced_packs = list(pack_docs)
        if args.meet is not None:
            other_doc = load_tvl_yaml(args.meet)
            if not isinstance(other_doc, dict):
                raise TypeError(f"Meet file {args.meet} must be a YAML mapping")
            other_is_pack = "pack" in other_doc and "tvl" not in other_doc
            if other_is_pack:
                validate_packs([other_doc])
                # The meet of two packs is a pack that holds both (the tighter bound of each), so it is checked as the
                # meet is built; composing a pack onto a pack is not a defined operation (RFC 0015 section 2.5).
                if "pack" not in composed or "tvl" in composed:
                    enforced_packs.append(other_doc)
            floor_provenance: list[dict[str, Any]] = floor_records([composed, other_doc], enforced_packs)
            composed, floor_provenance = compose_runtime_documents(
                composed,
                other_doc,
                operation="meet",
                floor_provenance=floor_provenance,
                lint_result=not enforced_packs,  # the packs are composed into the meet next; the last step lints
            )
        else:
            floor_provenance = floor_records([composed], pack_docs)
        for pack_doc in enforced_packs:
            composed, floor_provenance = compose_runtime_documents(
                pack_doc,
                composed,
                operation="overlay",
                floor_provenance=floor_provenance,
            )

        result: dict[str, Any] = {
            "ok": True,
            "file": str(args.file),
            "composed": composed,
        }
        if args.pack or floor_provenance:
            result["floor_provenance"] = floor_provenance

        # Write to output file if specified (before --validate so --validate checks the exact bytes written)
        emitted_yaml = yaml.safe_dump(composed, default_flow_style=False, sort_keys=False)
        if args.output:
            args.output.write_text(emitted_yaml, encoding="utf-8")
            result["output_file"] = str(args.output)

        # Optionally validate the exact composed YAML bytes written/emitted
        if args.validate:
            from tvl.lints import lint_module, lint_pack
            from tvl.schema import pack_validator
            from tvl.yaml_safe import safe_load as parse_yaml_safely
            from tvl_tools.cli_utils import blocking_issues
            from tvl_tools.tvl_validate.cli import _load_schema, _schema_issues

            raw_to_validate = args.output.read_text(encoding="utf-8") if args.output else emitted_yaml
            parsed_written = parse_yaml_safely(raw_to_validate)

            is_pack = "pack" in parsed_written and "tvl" not in parsed_written
            schema = pack_validator().schema if is_pack else _load_schema(Path(__file__))
            issues = _schema_issues(parsed_written, schema)
            if not issues:
                issues = lint_pack(parsed_written) if is_pack else lint_module(parsed_written, floor_provenance=floor_provenance)

            result["validation"] = {
                "ok": not blocking_issues(issues),
                "issues": issues,
            }

            if blocking_issues(issues):
                result["ok"] = False

        print_output(result, get_format(args), text_renderer)

        if not result["ok"]:
            sys.exit(2)

    except Exception as exc:  # noqa: BLE001
        from tvl.runtime import RuntimeClosedError

        if isinstance(exc, RuntimeClosedError):
            fmt = get_format(args)
            diag = {
                "ok": False,
                "file": str(args.file),
                "error": exc.code,
                "issues": [
                    {
                        "code": exc.code,
                        "message": exc.message,
                        "path": exc.path,
                        "severity": "error",
                    }
                ],
            }
            if fmt == "json":
                print(json.dumps(diag, indent=2))
            else:
                path = ".".join(str(part) for part in exc.path) or "<root>"
                print(f"Error: {exc.code} at {path}: {exc.message}", file=sys.stderr)
            sys.exit(2)
        handle_error(exc, args)


if __name__ == "__main__":
    main()
