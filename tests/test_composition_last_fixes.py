"""The last composition fixes (RFC 0015 sections 2.5, 2.8 and 2.9): one test or more per point, and for each the
nearest legitimate input, which must still be accepted."""

from __future__ import annotations

import copy
import io
import sys
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

import pytest
import yaml

import tvl_tools.tvl_compose.cli as compose_cli
from tests.test_rfc0015_composition import (
    _chain,
    _compile,
    _module,
    _monitor,
    _pack,
    _rate_requirement,
)
from tvl.canonical import RuntimeClosedError
from tvl.runtime_compiler import compile_runtime_document
from tvl.runtime_compose import compose_runtime_documents
from tvl.yaml_safe import safe_load


def _zero_requirement(name: str = "zt", event: str = "tool_call") -> dict:
    return {"name": name, "kind": "zero_tolerance", "unit": "invocation",
            "violation": {"pattern": "absence", "a": {"event": event, "tool": "payments.charge"}}}


def _zero_monitor(name: str, req: str, applies_to: str, min_samples: Optional[int]) -> dict:
    decision: dict[str, Any] = {"method": "exact_count_v1"}
    if min_samples is not None:
        decision["min_samples"] = min_samples
    return {"name": name, "requirement": req, "phase": "runtime", "applies_to": applies_to,
            "evidence": {"source": "customer_side"}, "window": {"tumbling_hours": 6, "grace_minutes": 30},
            "decision": decision, "episode": {"closure_windows": 2, "closure_max_age_hours": 24}}


def _zero_pack(min_samples: int = 200) -> dict:
    return {"tvl_version": "1.3", "pack": {"module": "acme.zt"}, "requirements": [_zero_requirement()],
            "monitors": [_zero_monitor("zt_m", "zt", "tenant_floor", min_samples)]}


def _zero_module(min_samples: Optional[int] = None, name: str = "mod_zt") -> dict:
    doc = _module()
    doc["requirements"].append(_zero_requirement())
    doc["monitors"].append(_zero_monitor(name, "zt", "agent", min_samples))
    return doc


def _run_compose(argv: list[str]) -> tuple[int, str]:
    old = sys.argv
    sys.argv = ["tvl-compose", *argv, "--format", "json"]
    out, err = io.StringIO(), io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(err):
            compose_cli.main()
        code = 0
    except SystemExit as exc:
        code = int(exc.code or 0)
    finally:
        sys.argv = old
    return code, out.getvalue() + err.getvalue()


def _write(path: Path, doc: Any) -> Path:
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return path


# --- L1: compose and compile read a module in one order -----------------------------------------------------------------

def test_l1_a_module_that_composes_with_a_pack_compiles_with_it_to_the_composed_contract() -> None:
    module, pack = _module(max_rate=0.05, min_samples=None), _pack("f")
    composed, _ = _chain(module, [pack])
    assert composed["monitors"][0]["decision"]["min_samples"] == 200
    assert _compile(module, [pack]) == _compile(composed, [pack])


def test_l1_a_missing_min_samples_the_pack_does_not_supply_is_still_refused() -> None:
    module = _module(max_rate=0.05, min_samples=None)
    with pytest.raises(RuntimeClosedError) as caught:
        _compile(module, [])
    assert caught.value.code == "runtime_invalid_profile"
    other = _pack("g")
    other["requirements"][0]["violation"]["a"]["event"] = "handoff"  # a floor of another identity: nothing is inherited
    with pytest.raises(RuntimeClosedError) as caught:
        _compile(module, [other])
    assert caught.value.code == "runtime_invalid_profile"


def test_l1_a_module_with_its_own_min_samples_still_compiles_with_the_pack() -> None:
    assert _compile(_module(max_rate=0.05, min_samples=200), [_pack("f")])


# --- L2: an omitted min_samples stays omitted through a meet --------------------------------------------------------------

def test_l2_a_meet_of_two_omitted_min_samples_writes_none_and_the_pack_then_fixes_it() -> None:
    met, _ = compose_runtime_documents(_zero_module(None), _zero_module(None), operation="meet")
    assert "min_samples" not in met["monitors"][0]["decision"]
    composed, _ = compose_runtime_documents(_zero_pack(200), met)
    assert composed["monitors"][0]["decision"]["min_samples"] == 200


def test_l2_the_command_line_meet_with_a_pack_composes(tmp_path: Path) -> None:
    a = _write(tmp_path / "a.yml", _zero_module(None))
    b = _write(tmp_path / "b.yml", _zero_module(None))
    f = _write(tmp_path / "f.yml", _zero_pack(200))
    code, text = _run_compose([str(a), "--pack", str(f), "--meet", str(b), "-o", str(tmp_path / "o.yml")])
    assert code == 0, text
    out = safe_load((tmp_path / "o.yml").read_text())
    assert [m["decision"]["min_samples"] for m in out["monitors"] if m["applies_to"] == "agent"] == [200]


def test_l2_written_values_still_have_to_equal_the_floor() -> None:
    met, _ = compose_runtime_documents(_zero_module(5), _zero_module(None), operation="meet")
    assert met["monitors"][0]["decision"]["min_samples"] == 5
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(_zero_pack(200), met)
    assert caught.value.code == "floor_min_samples_mismatch"
    equal, _ = compose_runtime_documents(_zero_module(200), _zero_module(None), operation="meet")
    assert compose_runtime_documents(_zero_pack(200), equal)[0]["monitors"][0]["decision"]["min_samples"] == 200


def test_l2_a_monitor_only_one_operand_declares_keeps_its_omission_too() -> None:
    a = _zero_module(None)
    b = _zero_module(None, name="other_zt")
    b["requirements"][0]["name"] = "zt2"
    b["requirements"][0]["violation"]["a"] = {"event": "tool_call", "tool": "payments.refund"}
    b["monitors"][0]["requirement"] = "zt2"
    met, _ = compose_runtime_documents(a, b, operation="meet")
    assert all("min_samples" not in m["decision"] for m in met["monitors"])


# --- L3: a meet of two valid packs works on the command line ------------------------------------------------------------------

def test_l3_the_command_line_meet_of_two_packs_gives_the_stricter_bound(tmp_path: Path) -> None:
    a = _write(tmp_path / "a.yml", _pack("f", max_rate=0.05))
    b = _write(tmp_path / "b.yml", _pack("f", max_rate=0.10))
    for first, second in ((a, b), (b, a)):
        code, text = _run_compose([str(first), "--meet", str(second), "-o", str(tmp_path / "o.yml")])
        assert code == 0, text
        out = safe_load((tmp_path / "o.yml").read_text())
        assert [float(r["max_rate"]) for r in out["requirements"]] == [0.05]
        assert "pack" in out and "tvl" not in out


def test_l3_a_pack_given_with_pack_operands_is_still_refused(tmp_path: Path) -> None:
    a = _write(tmp_path / "a.yml", _pack("f"))
    b = _write(tmp_path / "b.yml", _pack("f", max_rate=0.1))
    c = _write(tmp_path / "c.yml", _pack("g"))
    code, _ = _run_compose([str(a), "--pack", str(c), "--meet", str(b), "-o", str(tmp_path / "o.yml")])
    assert code == 2


def test_l3_a_pack_meet_a_module_still_composes(tmp_path: Path) -> None:
    a = _write(tmp_path / "a.yml", _pack("f", max_rate=0.05))
    m = _write(tmp_path / "m.yml", _module(max_rate=0.08))
    code, text = _run_compose([str(a), "--meet", str(m), "-o", str(tmp_path / "o.yml")])
    assert code == 0, text
    assert float(safe_load((tmp_path / "o.yml").read_text())["requirements"][0]["max_rate"]) == 0.05


# --- L4: the decision content of a meet does not depend on operand order -------------------------------------------------------

def _with_requirement(event: str, name: str, **extra: Any) -> dict:
    doc = _module()
    req = _rate_requirement(name, 0.05)
    req["violation"]["a"]["event"] = event
    req.update(extra)
    doc["requirements"].append(req)
    doc["monitors"].append(_monitor(f"{name}_m", name, applies_to="agent", min_samples=200))
    return doc


def test_l4_requirements_monitors_and_responses_come_in_one_order_whatever_the_operands() -> None:
    a, b = _with_requirement("error", "err_rate"), _with_requirement("handoff", "hand_rate")
    a["responses"] = [{"name": "z_resp", "rules": [{"id": "r1", "trigger": {"monitor": "err_rate_m", "event": "episode_opened"},
                                                   "do": "notify", "severity": "warning"}]}]
    b["responses"] = [{"name": "a_resp", "rules": [{"id": "r1", "trigger": {"monitor": "hand_rate_m", "event": "episode_opened"},
                                                   "do": "notify", "severity": "warning"}]}]
    ab, _ = compose_runtime_documents(a, b, operation="meet")
    ba, _ = compose_runtime_documents(b, a, operation="meet")
    for key in ("requirements", "monitors", "responses"):
        assert ab[key] == ba[key], key
    assert {r["name"] for r in ab["requirements"]} == {"err_rate", "hand_rate"}


def test_l4_blocks_promotion_is_true_when_either_operand_says_true() -> None:
    def doc(flag: Optional[bool]) -> dict:
        extra = {} if flag is None else {"blocks_promotion": flag}
        out = _with_requirement("error", "err_rate", **extra)
        out["tvl_version"] = "1.8"
        return out

    for first, second, expected in ((True, False, True), (False, True, True), (False, False, False),
                                    (True, True, True), (None, False, None), (False, None, None), (None, None, None)):
        met, _ = compose_runtime_documents(doc(first), doc(second), operation="meet")
        req = next(r for r in met["requirements"] if r["name"] == "err_rate")
        assert req.get("blocks_promotion") == expected, (first, second, req)


# --- L5: a pack's second monitor attaches to the module's own requirement -----------------------------------------------------

def _burn_pack() -> dict:
    pack = _pack("f")
    burn = _monitor("f_burn", "f_rate", applies_to="tenant_floor", min_samples=200)
    burn["decision"]["threshold_factor"] = 2
    del burn["decision"]["confidence"]
    del burn["episode"]
    pack["monitors"].append(burn)
    return pack


@pytest.mark.parametrize("module_requirement", ["f_rate", "mod_rate", "zz_rate"])
def test_l5_the_burn_monitor_attaches_to_the_module_requirement_whatever_its_name(module_requirement: str) -> None:
    module = _module(max_rate=0.04)
    module["requirements"][0]["name"] = module_requirement
    module["monitors"][0]["requirement"] = module_requirement
    composed, _ = compose_runtime_documents(_burn_pack(), module)
    burn = next(m for m in composed["monitors"] if m["name"] == "f_burn")
    assert burn["requirement"] == module_requirement and burn["applies_to"] == "tenant_floor"
    assert [r["name"] for r in composed["requirements"]] == [module_requirement]
    assert float(composed["requirements"][0]["max_rate"]) == 0.04
    assert _compile(module, [_burn_pack()]) == _compile(composed, [_burn_pack()])


def test_l5_a_same_named_requirement_of_another_identity_is_still_a_collision() -> None:
    module = _module(max_rate=0.05)
    module["requirements"][0]["name"] = "f_rate"
    module["requirements"][0]["violation"]["a"]["event"] = "handoff"
    module["monitors"][0]["requirement"] = "f_rate"
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(_burn_pack(), module)
    assert caught.value.code == "runtime_name_collision"


def test_l5_a_module_without_the_requirement_still_gets_the_pack_requirement_once() -> None:
    composed, _ = compose_runtime_documents(_burn_pack(), _module())
    assert [r["name"] for r in composed["requirements"]] == ["f_rate"]
    assert sorted(m["name"] for m in composed["monitors"]) == ["f_burn", "f_m"]


# --- L6: nothing the module wrote is filtered out of its contract ---------------------------------------------------------------

def _floor_rule_module(trigger: dict, rule_id: str = "page") -> tuple[dict, dict]:
    pack = _pack("f")
    module, _ = _chain(_module(), [pack])
    module["responses"] = [{"name": "mod_resp", "rules": [{"id": rule_id, "trigger": trigger, "do": "notify", "severity": "warning"}]}]
    return module, pack


def _rules(contract: dict) -> list[dict]:
    """The compiled rules (their ids are tokens in the contract, so the rules are counted and read by action)."""
    return [rule for resp in contract["declarations"].get("responses", []) for rule in resp["rules"]]


def test_l6_a_module_response_that_targets_a_floor_monitor_is_compiled() -> None:
    module, pack = _floor_rule_module({"monitor": "f_m", "event": "episode_opened"})
    rules = _rules(_compile(module, [pack]))
    assert [(r["do"], r["severity"]) for r in rules] == [("notify", "warning")]


def test_l6_a_rule_the_pack_wrote_is_still_not_in_the_module_contract() -> None:
    pack = _pack("f")
    pack["responses"] = [{"name": "f_resp", "rules": [{"id": "pr", "trigger": {"monitor": "f_m", "event": "episode_opened"},
                                                        "do": "notify", "severity": "warning"}]}]
    module = _with_requirement("handoff", "hand_rate")  # a monitor of another identity: the pack's monitor stays a floor
    module["responses"] = [{"name": "mod_resp", "rules": [{"id": "own", "trigger": {"monitor": "hand_rate_m", "event": "episode_opened"},
                                                          "do": "notify", "severity": "warning"}]}]
    contract = _compile(module, [pack])
    assert len(_rules(contract)) == 1
    composed, _ = _chain(module, [pack])
    assert [r["id"] for resp in composed["responses"] for r in resp["rules"]] == ["own", "pr"]
    assert _compile(composed, [pack]) == contract


# --- L11: the overlay reads a derived clause as the operational check does ------------------------------------------------------

def _overlay_over_derived(tmp_path: Path, base_clause: str, overlay_clause: str) -> tuple[bool, str]:
    base = {"tvl": {"module": "acme.d"}, "environment": {"snapshot_id": "2026-10-16T00:00:00Z", "context": {"x": 5}},
            "evaluation_set": {"dataset": "d"}, "tvars": [{"name": "n", "type": "int", "domain": [1, 2]}],
            "objectives": [{"name": "quality", "direction": "maximize"}],
            "promotion_policy": {"dominance": "epsilon_pareto", "alpha": 0.05, "min_effect": {"quality": 0.02}},
            "constraints": {"derived": [{"require": base_clause}]}}
    _write(tmp_path / "base.tvl.yml", base)
    (tmp_path / "o.overlay.yml").write_text(
        "_tvl_overlay: {extends: base.tvl.yml}\noverrides:\n  constraints:\n    derived:\n"
        f"      - require: '{overlay_clause}'\n", encoding="utf-8")
    try:
        compose_cli.compose(tmp_path / "o.overlay.yml")
        return True, ""
    except ValueError as exc:
        return False, str(exc)


@pytest.mark.parametrize("base_clause,overlay_clause", [
    ("env.context.x <= 1e2", "env.context.x <= 9e1"),
    ("env.context.x <= 100", "env.context.x <= 9e1"),
    ("env.context.x >= 1e1", "env.context.x >= 2.5e1"),
    ("env.context.x <= 100", "env.context.x <= 90"),
])
def test_l11_a_tightened_bound_in_any_number_spelling_is_a_tightening(tmp_path: Path, base_clause: str, overlay_clause: str) -> None:
    ok, text = _overlay_over_derived(tmp_path, base_clause, overlay_clause)
    assert ok, text


@pytest.mark.parametrize("base_clause,overlay_clause", [
    ("env.context.x <= 1e2", "env.context.x <= 2e2"),
    ("env.context.x <= 1e2", "env.context.x < 1e2 + 0"),
    ("env.context.x <= 100", "env.context.x <= 200"),
    ("env.context.x >= 1e1", "env.context.x >= 5e0"),
])
def test_l11_a_loosened_bound_is_still_a_dropped_clause(tmp_path: Path, base_clause: str, overlay_clause: str) -> None:
    ok, text = _overlay_over_derived(tmp_path, base_clause, overlay_clause)
    assert not ok and "was dropped by the overlay" in text


# --- L14: the known-version check comes first in the library compiler -----------------------------------------------------------

def _schedule_module(version: Any) -> dict:
    module = _module(max_rate=0.05)
    module["tvl_version"] = version
    module["responses"] = [{"name": "r", "rules": [{"id": "tick", "trigger": {"schedule": {"every_days": 1, "anchor": "2026-10-17T00:00:00Z"}},
                                                    "do": "notify", "severity": "info"}]}]
    return module


def test_l14_an_unknown_version_is_refused_before_any_construct_is_read() -> None:
    module = _schedule_module("99.0")
    with pytest.raises(RuntimeClosedError) as caught:
        compile_runtime_document(module, token_map_doc={"format": "tvl-token-map/1", "tokens": []})
    assert caught.value.code == "unknown_tvl_version"


def test_l14_an_unknown_pack_version_is_refused_first_too() -> None:
    pack = _pack("f")
    pack["tvl_version"] = "99.0"
    with pytest.raises(RuntimeClosedError) as caught:
        compile_runtime_document(_schedule_module("1.9"), packs=[pack], token_map_doc={"format": "tvl-token-map/1", "tokens": []})
    assert caught.value.code == "unknown_tvl_version"


def test_l14_a_known_version_still_compiles() -> None:
    module = _module(max_rate=0.05)
    module["tvl_version"] = "1.9"
    assert _compile(module, [])["declarations"]


# --- L15: a meet takes the newest explicit version, whichever operand states it ----------------------------------------------

@pytest.mark.parametrize("first,second,expected", [
    (None, "1.9", "1.9"), ("1.9", None, "1.9"), ("1.3", "1.9", "1.9"), ("1.9", "1.3", "1.9"),
    (None, None, None), ("1.8", "1.8", "1.8"),
])
def test_l15_the_meet_declares_the_newest_explicit_version(first: Optional[str], second: Optional[str], expected: Optional[str]) -> None:
    def doc(version: Optional[str]) -> dict:
        out = _module()
        del out["requirements"], out["monitors"], out["tvl_version"]
        if version is not None:
            out["tvl_version"] = version
        return out

    met, _ = compose_runtime_documents(doc(first), doc(second), operation="meet")
    assert met.get("tvl_version") == expected


# --- LX1: every number the dumper writes can be read again as the same value -------------------------------------------------

def _exact_text(value: Any) -> str:
    return getattr(value, "_raw_lexeme", None) or repr(value)


@pytest.mark.parametrize("text", [
    "1.000000000000000001e+39", "-1.000000000000000001e+39", "1.000000000000000001e-39", "9.99999999999999999999e+300",
    "1.5e+300", "0.100000000000000001", "0.30000000000000000001", "123456789.123456789123456789", "2.5",
])
def test_lx1_the_dumper_writes_numbers_the_loader_reads_as_the_same_exact_value(text: str) -> None:
    from tvl.model import bounded_fraction

    loaded = safe_load(f"x: {text}\n")["x"]
    again = safe_load(yaml.safe_dump({"x": loaded}))["x"]
    assert bounded_fraction(_exact_text(again)) == bounded_fraction(text)


def test_lx1_a_decimal_that_fits_stays_in_its_plain_spelling() -> None:
    loaded = safe_load("x: 0.100000000000000001\n")["x"]
    assert "0.100000000000000001" in yaml.safe_dump({"x": loaded})


def test_lx1_the_command_line_meet_writes_a_file_that_reads_again(tmp_path: Path) -> None:
    module = _module()
    text = yaml.safe_dump(module, sort_keys=False).replace("environment:", "environment:\n  context:\n    x: 1.000000000000000001e+39", 1)
    (tmp_path / "a.yml").write_text(text)
    (tmp_path / "b.yml").write_text(text)
    code, out = _run_compose([str(tmp_path / "a.yml"), "--meet", str(tmp_path / "b.yml"), "-o", str(tmp_path / "o.yml")])
    assert code == 0, out
    x = safe_load((tmp_path / "o.yml").read_text())["environment"]["context"]["x"]
    from tvl.model import bounded_fraction
    assert bounded_fraction(getattr(x, "_raw_lexeme", repr(x))) == bounded_fraction("1.000000000000000001e+39")


# --- a band without its own alpha: the effective alpha is compared in an overlay ------------------------------------------------

def _overlay_band(tmp_path: Path, base_alpha: Optional[float], over_alpha: Optional[float], over_band: Optional[dict] = None) -> tuple[bool, str]:
    band: dict[str, Any] = {"target": [0, 1], "test": "TOST"}
    base = {"tvl": {"module": "acme.b"}, "environment": {"snapshot_id": "2026-10-16T00:00:00Z"},
            "evaluation_set": {"dataset": "d"}, "tvars": [{"name": "n", "type": "int", "domain": [1, 2]}],
            "objectives": [{"name": "length", "band": dict(band)}],
            "promotion_policy": {"dominance": "epsilon_pareto", "alpha": base_alpha, "min_effect": {"length": 0.02}}}
    _write(tmp_path / "base.tvl.yml", base)
    overrides: dict[str, Any] = {}
    if over_alpha is not None:
        overrides["promotion_policy"] = {"alpha": over_alpha}
    if over_band is not None:
        overrides["objectives"] = [{"name": "length", "band": over_band}]
    (tmp_path / "o.overlay.yml").write_text(yaml.safe_dump({"_tvl_overlay": {"extends": "base.tvl.yml"}, "overrides": overrides}), encoding="utf-8")
    try:
        compose_cli.compose(tmp_path / "o.overlay.yml")
        return True, ""
    except ValueError as exc:
        return False, str(exc)


def test_band_alpha_an_inheriting_band_composed_unchanged_is_accepted(tmp_path: Path) -> None:
    ok, text = _overlay_band(tmp_path, 0.05, None)
    assert ok, text


def test_band_alpha_an_overlay_that_loosens_the_policy_alpha_loosens_the_band_and_is_refused(tmp_path: Path) -> None:
    ok, text = _overlay_band(tmp_path, 0.05, 0.10)
    assert not ok and "cannot raise band alpha" in text


def test_band_alpha_an_overlay_that_tightens_the_policy_alpha_is_accepted(tmp_path: Path) -> None:
    ok, text = _overlay_band(tmp_path, 0.05, 0.01)
    assert ok, text


def test_band_alpha_an_explicit_alpha_in_the_overlay_is_compared_with_the_inherited_one(tmp_path: Path) -> None:
    ok, text = _overlay_band(tmp_path, 0.05, None, {"target": [0, 1], "test": "TOST", "alpha": 0.10})
    assert not ok and "cannot raise band alpha" in text
    ok, text = _overlay_band(tmp_path, 0.05, None, {"target": [0, 1], "test": "TOST", "alpha": 0.01})
    assert ok, text


# --- max_unresolved_fraction on a monitor matched by a floor is fixed by the floor, as min_samples is -----------------------------

def _module_with_fraction(value: Any) -> dict:
    module = _module(max_rate=0.05)
    if value is None:
        del module["monitors"][0]["decision"]["max_unresolved_fraction"]
    else:
        module["monitors"][0]["decision"]["max_unresolved_fraction"] = value
    return module


@pytest.mark.parametrize("value", [0, 0.01, 0.1, 0.0500001])
def test_fraction_a_different_value_in_either_direction_is_refused_naming_both_declarations(value: float) -> None:
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(_pack("f"), _module_with_fraction(value))
    assert caught.value.code == "floor_max_unresolved_fraction_mismatch"
    assert caught.value.path[-2:] == ["decision", "max_unresolved_fraction"]
    message = caught.value.message
    assert "max_unresolved_fraction" in message and "'f_m'" in message and "'acme.floors_f'" in message and "'mod_m'" in message


@pytest.mark.parametrize("value", [0.05, 0.050, 5e-2, None])
def test_fraction_the_floors_value_in_any_spelling_or_none_composes_and_compiles(value: Optional[float]) -> None:
    composed, _ = compose_runtime_documents(_pack("f"), _module_with_fraction(value))
    assert Fraction(str(composed["monitors"][0]["decision"]["max_unresolved_fraction"])) == Fraction(1, 20)
    assert _compile(_module_with_fraction(value), [_pack("f")]) == _compile(composed, [_pack("f")])


def test_fraction_an_omitted_value_inherits_the_floors_even_when_it_is_not_the_default() -> None:
    pack = _pack("f")
    pack["monitors"][0]["decision"]["max_unresolved_fraction"] = 0.02
    composed, _ = compose_runtime_documents(pack, _module_with_fraction(None))
    assert composed["monitors"][0]["decision"]["max_unresolved_fraction"] == 0.02


def test_fraction_an_overlay_cannot_change_it_in_either_direction() -> None:
    composed, provenance = compose_runtime_documents(_pack("f"), _module(max_rate=0.05))
    for value in (0.01, 0.1):
        overlay = copy.deepcopy(composed)
        overlay["monitors"][0]["decision"]["max_unresolved_fraction"] = value
        with pytest.raises(RuntimeClosedError) as caught:
            compose_runtime_documents(composed, overlay, floor_provenance=provenance)
        assert caught.value.code == "floor_max_unresolved_fraction_mismatch"


def test_fraction_a_later_pack_with_another_value_is_refused() -> None:
    first = _pack("f")
    second = _pack("g")
    second["monitors"][0]["decision"]["max_unresolved_fraction"] = 0.02
    composed, provenance = compose_runtime_documents(first, _module(max_rate=0.05))
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(second, composed, floor_provenance=provenance)
    assert caught.value.code == "floor_max_unresolved_fraction_mismatch"


@pytest.mark.parametrize("pack_first", [True, False])
def test_fraction_a_meet_with_a_pack_on_either_side_is_refused_when_different(pack_first: bool) -> None:
    operands = (_pack("f"), _module_with_fraction(0.01))
    first, second = operands if pack_first else operands[::-1]
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(first, second, operation="meet")
    assert caught.value.code == "floor_max_unresolved_fraction_mismatch"
    ok, _ = compose_runtime_documents(*(_pack("f"), _module_with_fraction(None))[:: 1 if pack_first else -1], operation="meet")
    assert ok["monitors"][0]["decision"]["max_unresolved_fraction"] == 0.05


def test_fraction_an_omitted_value_stays_omitted_through_a_meet_until_the_pack_is_applied(tmp_path: Path) -> None:
    both = [_write(tmp_path / f"{n}.yml", _module(max_rate=0.05, min_samples=None) | {}) for n in ("a", "b")]
    for path in both:
        doc = yaml.safe_load(path.read_text())
        del doc["monitors"][0]["decision"]["max_unresolved_fraction"]
        _write(path, doc)
    pack = _write(tmp_path / "f.yml", _pack("f"))
    code, text = _run_compose([str(both[0]), "--pack", str(pack), "--meet", str(both[1]), "-o", str(tmp_path / "o.yml")])
    assert code == 0, text
    decision = safe_load((tmp_path / "o.yml").read_text())["monitors"][0]["decision"]
    assert (decision["min_samples"], decision["max_unresolved_fraction"]) == (200, 0.05)
    code, _ = _run_compose([str(both[0]), "--meet", str(both[1]), "-o", str(tmp_path / "n.yml")])
    assert code == 2  # without a pack nothing supplies the value a clopper monitor requires


def test_fraction_a_monitor_no_floor_matches_keeps_the_tightening_rule() -> None:
    other = _pack("g")
    other["requirements"][0]["violation"]["a"]["event"] = "handoff"
    composed, provenance = compose_runtime_documents(other, _module_with_fraction(0.01))
    assert composed["monitors"][0]["decision"]["max_unresolved_fraction"] == 0.01
    looser = copy.deepcopy(composed)
    looser["monitors"][0]["decision"]["max_unresolved_fraction"] = 0.04
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(composed, looser, floor_provenance=provenance)
    assert caught.value.code == "runtime_overlay_weakens"


@pytest.mark.parametrize("field, floor, other", [("min_samples", 200, 201), ("max_unresolved_fraction", 0.05, 0.01)])
@pytest.mark.parametrize("writer", [0, 1])
def test_a_value_only_one_operand_of_a_meet_wrote_is_kept_whichever_operand_that_is(
    tmp_path: Path, field: str, floor: Any, other: Any, writer: int
) -> None:
    pack = _write(tmp_path / "f.yml", _pack("f"))
    for value, accepted in ((floor, True), (other, False)):
        operands = [_module(max_rate=0.05), _module(max_rate=0.05)]
        operands[writer]["monitors"][0]["decision"][field] = value
        del operands[1 - writer]["monitors"][0]["decision"][field]
        met, _ = compose_runtime_documents(operands[0], operands[1], operation="meet")
        assert met["monitors"][0]["decision"][field] == value
        paths = [_write(tmp_path / f"{n}.yml", doc) for n, doc in zip("ab", operands)]
        code, text = _run_compose([str(paths[0]), "--meet", str(paths[1]), "--pack", str(pack), "-o", str(tmp_path / "o.yml")])
        assert (code == 0) == accepted, text
        assert accepted or f"floor_{field}_mismatch" in text
