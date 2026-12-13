"""Composition keeps exact numbers, enforces every pack on every result, and loses nothing silently.

Each test states a rule of RFC 0015 (sections 2.5, 2.8, 2.9) and drives it through the real command line or the library
function the command calls.
"""

from __future__ import annotations

import copy
import json
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

import pytest
import yaml

import tvl_tools.tvl_compile_runtime.cli as compile_cli
import tvl_tools.tvl_compose.cli as compose_cli
from tvl.canonical import RuntimeClosedError
from tvl.lints import lint_module, lint_pack
from tvl.model import exact_number_or_none
from tvl.runtime_compose import compose_runtime_documents, validate_packs
from tvl.runtime_projection import token_map_template
from tvl.yaml_safe import safe_load

from tests.test_rfc0015_composition import _module, _monitor, _pack

BIG = 9007199254740993  # 2**53 + 1: not a binary64 number


def _write(path: Path, doc: Any) -> Path:
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return path


def _compose(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, argv: list[str]) -> tuple[Optional[str], str]:
    """Run tvl-compose; return (error code or None, stdout)."""
    monkeypatch.setattr(sys, "argv", ["tvl-compose", *argv, "--format", "json"])
    try:
        compose_cli.main()
        code = 0
    except SystemExit as exc:
        code = int(exc.code or 0)
    out = capsys.readouterr().out
    if code == 0:
        return None, out
    try:
        return json.loads(out).get("error"), out
    except ValueError:
        return out[:200], out


def _aggregate(name: str, direction: str, bound: Any) -> dict:
    return {
        "name": name, "kind": "aggregate_bound", "unit": "invocation",
        "aggregate": {"op": "sum", "metric": "cost_usd", "source_digest": "a" * 64},
        "bound": {direction: bound},
    }


def _aggregate_monitor(name: str, req: str, applies_to: str) -> dict:
    return {
        "name": name, "requirement": req, "phase": "runtime", "applies_to": applies_to,
        "evidence": {"source": "customer_side", "deployment_environment": "production"},
        "window": {"tumbling_hours": 24, "grace_minutes": 30},
        "decision": {"method": "exact_aggregate_v1"},
        "episode": {"closure_windows": 2, "closure_max_age_hours": 72},
    }


def _aggregate_pack(direction: str, bound: Any) -> dict:
    return {
        "tvl_version": "1.5", "pack": {"module": "acme.agg"},
        "requirements": [_aggregate("floor_agg", direction, bound)],
        "monitors": [_aggregate_monitor("floor_agg_m", "floor_agg", "tenant_floor")],
    }


def _aggregate_module(direction: str, bound: Any) -> dict:
    doc = _module()
    doc["tvl_version"] = "1.5"
    doc["requirements"] = [_aggregate("mod_agg", direction, bound)]
    doc["monitors"] = [_aggregate_monitor("mod_agg_m", "mod_agg", "agent")]
    return doc


# --- numbers never pass through binary64 ---------------------------------------------------------------------------

@pytest.mark.parametrize("direction", ["lte", "gte"])
@pytest.mark.parametrize("operation", ["overlay", "meet"])
def test_an_integer_aggregate_bound_beyond_2_53_survives_pack_composition_and_the_meet(direction: str, operation: str) -> None:
    tight = BIG if direction == "gte" else BIG - 2
    loose = BIG - 2 if direction == "gte" else BIG
    pack, module = _aggregate_pack(direction, tight), _aggregate_module(direction, tight)
    composed, _ = compose_runtime_documents(pack, module)
    assert composed["requirements"][0]["bound"] == {direction: tight}
    assert type(composed["requirements"][0]["bound"][direction]) is int
    met, _ = compose_runtime_documents(_aggregate_pack(direction, tight), _aggregate_module(direction, loose), operation="meet")
    assert met["requirements"][0]["bound"] == {direction: tight}
    assert type(met["requirements"][0]["bound"][direction]) is int


def test_composing_an_exact_aggregate_pack_again_from_the_written_file_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    pack = _write(tmp_path / "pack.yml", _aggregate_pack("gte", BIG))
    module = _write(tmp_path / "module.yml", _aggregate_module("gte", BIG))
    first = tmp_path / "first.yml"
    assert _compose(monkeypatch, capsys, [str(module), "--pack", str(pack), "-o", str(first)])[0] is None
    written = safe_load(first.read_text())
    assert [r["bound"] for r in written["requirements"]] == [{"gte": BIG}]
    assert _compose(monkeypatch, capsys, [str(first), "--pack", str(pack), "-o", str(tmp_path / "second.yml")])[0] is None
    assert safe_load((tmp_path / "second.yml").read_text()) == written


def test_the_dumper_writes_a_number_read_from_a_file_as_a_text_that_reads_as_the_same_exact_value() -> None:
    text = "x: 0.100000000000000001\ny: [9007199254740993.0, -1.00000000000000000001e-3, 0.5, 3]\n"
    loaded = safe_load(text)
    again = safe_load(yaml.safe_dump(loaded, sort_keys=False))
    assert exact_number_or_none(again["x"]) == Fraction(100000000000000001, 10 ** 18)
    assert [exact_number_or_none(v) for v in again["y"]] == [exact_number_or_none(v) for v in loaded["y"]]
    assert exact_number_or_none(again["y"][0]) == 9007199254740993
    assert yaml.safe_dump(again, sort_keys=False) == yaml.safe_dump(loaded, sort_keys=False)


def test_a_float_domain_value_with_more_than_17_digits_survives_the_written_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    module = _module()
    module["tvars"].append({"name": "x", "type": "enum[float]", "domain": [0.1]})
    raw = yaml.safe_dump(module, sort_keys=False).replace("- 0.1\n", "- 0.100000000000000001\n")
    assert "0.100000000000000001" in raw
    module_path = tmp_path / "module.yml"
    module_path.write_text(raw)
    pack = _write(tmp_path / "pack.yml", _pack("f"))
    first = tmp_path / "first.yml"
    assert _compose(monkeypatch, capsys, [str(module_path), "--pack", str(pack), "-o", str(first)])[0] is None
    domain = next(t for t in safe_load(first.read_text())["tvars"] if t["name"] == "x")["domain"]
    assert [exact_number_or_none(v) for v in domain] == [Fraction(100000000000000001, 10 ** 18)]
    assert _compose(monkeypatch, capsys, [str(first), "--pack", str(pack), "-o", str(tmp_path / "second.yml")])[0] is None


def _derived_base(bound: str) -> dict:
    base = _module()
    base["environment"]["context"] = {"n": 1}
    base["constraints"] = {"derived": [{"require": f"env.context.n >= {bound}"}]}
    return base


@pytest.mark.parametrize(
    "base_bound, overlay_bound",
    [("9007199254740993", "9007199254740992"), ("0.100000000000000001", "0.1"), ("9007199254740992", "9007199254740991")],
)
def test_a_derived_overlay_bound_is_compared_as_an_exact_rational(tmp_path: Path, base_bound: str, overlay_bound: str) -> None:
    _write(tmp_path / "base.tvl.yml", _derived_base(base_bound))
    weaker = _write(tmp_path / "weaker.overlay.yml", {
        "_tvl_overlay": {"extends": "base.tvl.yml"},
        "overrides": {"constraints": {"derived": [{"require": f"env.context.n >= {overlay_bound}"}]}},
    })
    with pytest.raises(ValueError, match="was dropped by the overlay"):
        compose_cli.compose(weaker)
    stricter = _write(tmp_path / "stricter.overlay.yml", {
        "_tvl_overlay": {"extends": "base.tvl.yml"},
        "overrides": {"constraints": {"derived": [{"require": f"env.context.n >= {overlay_bound}"}]}},
    })
    _write(tmp_path / "base2.tvl.yml", _derived_base(overlay_bound))
    ok = _write(tmp_path / "ok.overlay.yml", {
        "_tvl_overlay": {"extends": "base2.tvl.yml"},
        "overrides": {"constraints": {"derived": [{"require": f"env.context.n >= {base_bound}"}]}},
    })
    assert compose_cli.compose(ok)["constraints"]["derived"] == [{"require": f"env.context.n >= {base_bound}"}]
    assert stricter.exists()


def test_band_and_chance_comparisons_use_exact_values(tmp_path: Path) -> None:
    base = _module()
    base["objectives"] = [{"name": "quality", "direction": "maximize"},
                          {"name": "len", "band": {"target": [0.1, 0.5], "alpha": 0.05}}]
    base["promotion_policy"]["min_effect"]["len"] = 0.02
    _write(tmp_path / "base.tvl.yml", base)
    overlay = {"_tvl_overlay": {"extends": "base.tvl.yml"},
               "overrides": {"objectives": [{"name": "quality", "direction": "maximize"},
                                            {"name": "len", "band": {"target": {"center": 0.3, "tol": 0.2}, "alpha": 0.05}}]}}
    assert compose_cli.compose(_write(tmp_path / "same.overlay.yml", overlay))
    overlay["overrides"]["objectives"][1]["band"]["target"] = [0.1, 0.5000000001]
    with pytest.raises(ValueError, match="cannot widen band"):
        compose_cli.compose(_write(tmp_path / "wider.overlay.yml", overlay))


# --- retention keys come from the parsed formula ------------------------------------------------------------------

def _implication_base(clause: dict) -> dict:
    base = _module()
    base["tvars"] = [{"name": "n", "type": "enum[int]", "domain": [1, 2, 3]}]
    base["constraints"] = {"structural": [clause]}
    return base


@pytest.mark.parametrize(
    "before, after",
    [
        ({"when": "n = 1 => n = 2", "then": "n = 3"}, {"expr": "n = 1 => n = 2 => n = 3"}),
        ({"expr": "n = 1 => n = 2 => n = 3"}, {"when": "n = 1 => n = 2", "then": "n = 3"}),
    ],
)
def test_two_different_implications_are_two_different_clauses(tmp_path: Path, before: dict, after: dict) -> None:
    _write(tmp_path / "base.tvl.yml", _implication_base(before))
    overlay = _write(tmp_path / "o.overlay.yml", {
        "_tvl_overlay": {"extends": "base.tvl.yml"}, "overrides": {"constraints": {"structural": [after]}}})
    with pytest.raises(ValueError, match="was dropped by the overlay"):
        compose_cli.compose(overlay)


@pytest.mark.parametrize(
    "before, after",
    [
        ({"when": "n = 1", "then": "n = 2"}, {"expr": "n = 1 => n = 2"}),
        ({"expr": "n=1   or  n = 2"}, {"expr": "(n = 1 or n = 2)"}),
        ({"when": "n = 1 or n = 2", "then": "n = 3"}, {"expr": "(n = 1 or n = 2) => n = 3"}),
    ],
)
def test_the_same_formula_written_two_ways_is_one_clause(tmp_path: Path, before: dict, after: dict) -> None:
    _write(tmp_path / "base.tvl.yml", _implication_base(before))
    overlay = _write(tmp_path / "o.overlay.yml", {
        "_tvl_overlay": {"extends": "base.tvl.yml"}, "overrides": {"constraints": {"structural": [after]}}})
    assert compose_cli.compose(overlay)["constraints"]["structural"] == [after]


# --- every pack given to a command holds in the command's result --------------------------------------------------

def test_a_meet_with_a_pack_is_checked_against_the_pack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    a, floor = _write(tmp_path / "a.yml", _module()), _write(tmp_path / "f.yml", _pack("f"))
    loose = _write(tmp_path / "loose.yml", _module(max_rate=0.10))
    out = tmp_path / "m.yml"
    code, _ = _compose(monkeypatch, capsys, [str(a), "--pack", str(floor), "--meet", str(loose), "-o", str(out)])
    assert code == "requirement_weaker_than_floor"
    assert not out.exists()


def test_a_meet_with_a_stricter_monitor_of_another_name_satisfies_the_pack_in_both_orders_and_composes_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    floor = _write(tmp_path / "f.yml", _pack("f"))
    plain = _write(tmp_path / "plain.yml", _module())
    strict = _write(tmp_path / "strict.yml", _module(max_rate=0.02))
    written = []
    for index, (first, second) in enumerate(((plain, strict), (strict, plain))):
        out = tmp_path / f"m{index}.yml"
        assert _compose(monkeypatch, capsys, [str(first), "--pack", str(floor), "--meet", str(second), "-o", str(out)])[0] is None
        written.append(safe_load(out.read_text()))
        assert [r["max_rate"] for r in written[-1]["requirements"]] == [0.02]
        assert _compose(monkeypatch, capsys, [str(out), "--pack", str(floor), "-o", str(tmp_path / f"again{index}.yml")])[0] is None
    assert written[0] == written[1]


def test_every_module_monitor_of_a_floors_key_is_held_to_the_floor() -> None:
    """Two module monitors of one key (a carried floor and an agent monitor): both are checked, whatever their order."""
    carried, provenance = compose_runtime_documents(_pack("f"), _module())
    agent = _module(max_rate=0.10)
    for first, second in ((carried, agent), (agent, carried)):
        met, prov = compose_runtime_documents(first, second, operation="meet", floor_provenance=provenance)
        with pytest.raises(RuntimeClosedError) as err:
            compose_runtime_documents(_pack("f"), met, floor_provenance=prov)
        assert err.value.code == "requirement_weaker_than_floor"


# --- a raw meet is defined only for the runtime sections -----------------------------------------------------------

def _with_model_constraint(value: str) -> dict:
    doc = _module()
    doc["tvars"] = [{"name": "model", "type": "enum[str]", "domain": ["small", "large"]}]
    doc["constraints"] = {"structural": [{"expr": f"model = '{value}'"}]}
    return doc


@pytest.mark.parametrize("first, second", [("small", "large"), ("large", "small")])
def test_a_meet_of_modules_with_different_constraints_is_refused_in_both_orders(first: str, second: str) -> None:
    with pytest.raises(RuntimeClosedError) as err:
        compose_runtime_documents(_with_model_constraint(first), _with_model_constraint(second), operation="meet")
    assert err.value.code == "meet_incompatible_sections"
    assert "constraints" in err.value.message and "overlay" in err.value.message
    assert err.value.path == ["constraints"]


def test_the_message_names_every_differing_section_and_both_operands() -> None:
    left, right = _module(), _module()
    right["tvl"]["module"] = "acme.other"
    right["objectives"] = [{"name": "quality", "direction": "minimize"}]
    right["exploration"] = {"budgets": {"max_trials": 5}}
    with pytest.raises(RuntimeClosedError) as err:
        compose_runtime_documents(left, right, operation="meet")
    assert err.value.code == "meet_incompatible_sections"
    for needle in ("objectives", "exploration", "acme.bot", "acme.other", "first operand", "second operand"):
        assert needle in err.value.message, needle
    assert "tvars" not in err.value.message and "environment" not in err.value.message


def test_a_meet_keeps_equal_sections_and_takes_only_names_and_the_newer_version_from_the_operands() -> None:
    left, right = _module(max_rate=0.05), _module(max_rate=0.02)
    right["tvl"]["module"] = "acme.other"
    right["tvl_version"] = "1.5"
    forward, _ = compose_runtime_documents(left, right, operation="meet")
    backward, _ = compose_runtime_documents(right, left, operation="meet")
    assert forward["tvl"]["module"] == "acme.bot" and backward["tvl"]["module"] == "acme.other"
    assert forward["tvl_version"] == backward["tvl_version"] == "1.5"
    forward["tvl"], backward["tvl"] = {}, {}
    assert forward == backward


def test_an_absent_section_is_not_equal_to_a_present_one() -> None:
    left, right = _module(), _module()
    right["constraints"] = {"structural": [{"expr": "model = 'small'"}]}
    with pytest.raises(RuntimeClosedError) as err:
        compose_runtime_documents(left, right, operation="meet")
    assert err.value.code == "meet_incompatible_sections"


def test_the_command_refuses_a_meet_of_incompatible_sections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    a, b = _write(tmp_path / "a.yml", _with_model_constraint("small")), _write(tmp_path / "b.yml", _with_model_constraint("large"))
    code, out = _compose(monkeypatch, capsys, [str(a), "--meet", str(b), "-o", str(tmp_path / "o.yml")])
    assert code == "meet_incompatible_sections"
    assert not (tmp_path / "o.yml").exists()
    assert "overlay" in out


# --- nothing in a pack disappears without a message ----------------------------------------------------------------

def _unmonitored_pack() -> dict:
    pack = _pack("f")
    pack["monitors"] = []
    return pack


def test_a_pack_requirement_that_no_monitor_observes_is_refused_by_the_lint_and_by_every_reader() -> None:
    issues = [i for i in lint_pack(_unmonitored_pack()) if i["severity"] == "error"]
    assert [i["code"] for i in issues] == ["pack_requirement_unmonitored"]
    assert issues[0]["path"] == ["requirements", 0, "name"]
    with pytest.raises(RuntimeClosedError) as err:
        validate_packs([_unmonitored_pack()])
    assert err.value.code == "pack_requirement_unmonitored"
    with pytest.raises(RuntimeClosedError) as err:
        compose_runtime_documents(_unmonitored_pack(), _module())
    assert err.value.code == "pack_requirement_unmonitored"
    with pytest.raises(RuntimeClosedError) as err:
        compose_runtime_documents(_unmonitored_pack(), _module(), operation="meet")
    assert err.value.code == "pack_requirement_unmonitored"


def test_the_commands_refuse_a_pack_with_an_unmonitored_requirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    pack, module = _write(tmp_path / "p.yml", _unmonitored_pack()), _write(tmp_path / "m.yml", _module())
    assert _compose(monkeypatch, capsys, [str(module), "--pack", str(pack), "-o", str(tmp_path / "o.yml")])[0] == "pack_requirement_unmonitored"
    assert _compose(monkeypatch, capsys, [str(module), "--meet", str(pack), "-o", str(tmp_path / "o.yml")])[0] == "pack_requirement_unmonitored"
    tokens = token_map_template([_module()])
    token_file = tmp_path / "tokens.json"
    token_file.write_text(json.dumps(tokens))
    code, result = compile_cli.run_cli([str(module), "--pack", str(pack), "--token-map", str(token_file),
                                         "--out-dir", str(tmp_path / "out"), "--format", "json"])
    capsys.readouterr()
    assert code == 2 and result["issues"][0]["code"] == "pack_requirement_unmonitored"


def test_a_pack_with_a_primary_and_a_burn_monitor_on_one_requirement_composes() -> None:
    pack = _pack("f")
    burn = _monitor("f_burn", "f_rate", applies_to="tenant_floor", min_samples=200)
    burn["decision"]["threshold_factor"] = 2
    del burn["decision"]["confidence"], burn["episode"]
    pack["monitors"].append(burn)
    composed, _ = compose_runtime_documents(pack, _module())
    assert sorted(m["name"] for m in composed["monitors"]) == ["f_burn", "f_m"]
    assert [r["name"] for r in composed["requirements"]] == ["f_rate"]


# --- versions are checked first, everywhere ------------------------------------------------------------------------

@pytest.mark.parametrize("version", ["99.0", "1.10", "2.0", "x"])
def test_an_unknown_version_is_reported_first_for_a_pack_and_for_a_runtime_module(version: str) -> None:
    pack = _pack("f")
    pack["tvl_version"] = version
    assert [i["code"] for i in lint_pack(pack)] == ["unknown_tvl_version"]
    module = _module(max_rate=0.05)
    module["tvl_version"] = version
    assert [i["code"] for i in lint_module(module) if i["severity"] == "error"] == ["unknown_tvl_version"]
    module["pack"] = {"module": "x"}  # a malformed document still gets the version first
    assert lint_pack({"tvl_version": version, "pack": {}, "requirements": 3})[0]["code"] == "unknown_tvl_version"


@pytest.mark.parametrize("which", ["pack", "module"])
def test_every_library_function_checks_the_version_before_anything_else(which: str) -> None:
    pack, module = _pack("f"), _module()
    bad = pack if which == "pack" else module
    bad["tvl_version"] = "99.0"
    for call in (
        lambda: validate_packs([pack]) if which == "pack" else compose_runtime_documents(pack, module),
        lambda: compose_runtime_documents(pack, module),
        lambda: compose_runtime_documents(module, copy.deepcopy(module), operation="meet") if which == "module"
        else compose_runtime_documents(pack, module, operation="meet"),
    ):
        with pytest.raises(RuntimeClosedError) as err:
            call()
        assert err.value.code == "unknown_tvl_version"


def test_the_compile_command_reads_the_version_first(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    pack = _pack("f")
    pack["tvl_version"] = "99.0"
    module = _write(tmp_path / "m.yml", _module())
    pack_path = _write(tmp_path / "p.yml", pack)
    tokens = tmp_path / "t.json"
    tokens.write_text(json.dumps(token_map_template([_module(), _pack("f")])))
    code, result = compile_cli.run_cli([str(module), "--pack", str(pack_path), "--token-map", str(tokens),
                                         "--out-dir", str(tmp_path / "out"), "--format", "json"])
    capsys.readouterr()
    assert code == 2 and result["issues"][0]["code"] == "unknown_tvl_version"
    bad_module = _module()
    bad_module["tvl_version"] = "99.0"
    code, result = compile_cli.run_cli([str(_write(tmp_path / "bm.yml", bad_module)), "--token-map", str(tokens),
                                         "--out-dir", str(tmp_path / "out2"), "--format", "json"])
    capsys.readouterr()
    assert code == 2 and result["issues"][0]["code"] == "unknown_tvl_version"
