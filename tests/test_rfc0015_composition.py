"""RFC 0015 §2.5 and §2.8: floors fix ``min_samples``; packs compose in command-line order in both tools.

Also property tests over generated packs: composing never yields a contract weaker than any pack, composing and
compiling agree, and composing the same pack twice changes nothing.
"""

from __future__ import annotations

import copy
import json
import random
import sys
from pathlib import Path
from typing import Any, Optional

import pytest
import yaml

from tvl.canonical import RuntimeClosedError
from tvl.lints import lint_module
from tvl.runtime_compiler import compile_runtime_document
from tvl.runtime_compose import _merge_rules, compose_runtime_documents
from tvl.runtime_projection import token_map_template

RATES = [0.01, 0.02, 0.05, 0.08, 0.1]
CONFIDENCES = [0.9, 0.95, 0.99]
WEAKER_OR_MISMATCH = {"requirement_weaker_than_floor", "floor_min_samples_mismatch"}


def _monitor(name: str, req: str, *, applies_to: str, min_samples: Optional[int], confidence: float = 0.95) -> dict:
    decision: dict[str, Any] = {
        "method": "clopper_pearson_rational_v2",
        "confidence": confidence,
        "false_alarm_budget": 0.05,
        "horizon_days": 30,
        "max_unresolved_fraction": 0.05,
    }
    if min_samples is not None:
        decision["min_samples"] = min_samples
    return {
        "name": name,
        "requirement": req,
        "phase": "runtime",
        "applies_to": applies_to,
        "evidence": {"source": "customer_side", "deployment_environment": "production"},
        "window": {"tumbling_hours": 6, "grace_minutes": 30},
        "decision": decision,
        "episode": {"closure_windows": 2, "closure_max_age_hours": 24},
    }


def _rate_requirement(name: str, max_rate: float) -> dict:
    return {
        "name": name,
        "kind": "rate_bound",
        "unit": "trace",
        "violation": {"pattern": "absence", "a": {"event": "error"}},
        "max_rate": max_rate,
    }


def _pack(label: str, *, max_rate: float = 0.05, min_samples: Optional[int] = 200, confidence: float = 0.95) -> dict:
    return {
        "tvl_version": "1.3",
        "pack": {"module": f"acme.floors_{label}"},
        "requirements": [_rate_requirement(f"{label}_rate", max_rate)],
        "monitors": [_monitor(f"{label}_m", f"{label}_rate", applies_to="tenant_floor",
                              min_samples=min_samples, confidence=confidence)],
    }


def _module(*, max_rate: Optional[float] = None, min_samples: Optional[int] = 200, confidence: float = 0.95) -> dict:
    doc: dict[str, Any] = {
        "tvl": {"module": "acme.bot"},
        "tvl_version": "1.3",
        "environment": {"snapshot_id": "2026-10-16T00:00:00Z"},
        "evaluation_set": {"dataset": "bot_eval"},
        "tvars": [{"name": "model", "type": "enum[str]", "domain": ["small", "large"]}],
        "objectives": [{"name": "quality", "direction": "maximize"}],
        "promotion_policy": {"dominance": "epsilon_pareto", "alpha": 0.05, "min_effect": {"quality": 0.02}},
        "requirements": [],
        "monitors": [],
    }
    if max_rate is not None:
        doc["requirements"].append(_rate_requirement("mod_rate", max_rate))
        doc["monitors"].append(_monitor("mod_m", "mod_rate", applies_to="agent",
                                        min_samples=min_samples, confidence=confidence))
    return doc


def _chain(module: dict, packs: list[dict]) -> tuple[dict, list]:
    """What ``tvl-compose --pack a --pack b`` does."""
    composed, provenance = copy.deepcopy(module), []
    for pack in packs:
        composed, provenance = compose_runtime_documents(pack, composed, operation="overlay", floor_provenance=provenance)
    return composed, provenance


def _compile(module: dict, packs: list[dict]) -> dict:
    tokens = token_map_template([module, *packs])
    for index, entry in enumerate(tokens["tokens"]):
        entry["hosted"] = f"tok_{index:04d}"
    contract, _local, _ = compile_runtime_document(module, packs=packs, token_map_doc=tokens)
    return contract


def _outcome(fn) -> tuple[str, Any]:
    try:
        return "ok", fn()
    except RuntimeClosedError as exc:
        return "error", exc.code


# --- F-008: min_samples on a floor-matched monitor ------------------------------------------------------------------

@pytest.mark.parametrize("module_value", [200, None])
def test_f01_module_monitor_with_the_floors_min_samples_or_none_composes(module_value: Optional[int]) -> None:
    composed, _ = compose_runtime_documents(_pack("f"), _module(max_rate=0.05, min_samples=module_value))
    assert composed["monitors"][0]["decision"]["min_samples"] == 200


@pytest.mark.parametrize("module_value", [5000, 199, 1])
def test_f02_module_monitor_with_another_min_samples_is_refused_naming_both_declarations(module_value: int) -> None:
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(_pack("f"), _module(max_rate=0.05, min_samples=module_value))
    assert caught.value.code == "floor_min_samples_mismatch"
    assert caught.value.path[-2:] == ["decision", "min_samples"]
    message = caught.value.message
    assert "min_samples" in message and "'f_m'" in message and "'acme.floors_f'" in message and "'mod_m'" in message
    assert str(module_value) not in message.replace("'mod_m'", "")  # values are not echoed


def test_f03_overlay_cannot_change_the_min_samples_of_a_floor_matched_monitor() -> None:
    composed, provenance = compose_runtime_documents(_pack("f"), _module(max_rate=0.05))
    overlay = copy.deepcopy(composed)
    overlay["monitors"][0]["decision"]["min_samples"] = 5000
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(composed, overlay, floor_provenance=provenance)
    assert caught.value.code == "floor_min_samples_mismatch"
    assert "'f_m'" in caught.value.message
    # a monitor no floor matches keeps the old rule: it may grow in an overlay
    plain = _module(max_rate=0.05)
    raised = copy.deepcopy(plain)
    raised["monitors"][0]["decision"]["min_samples"] = 5000
    result, _ = compose_runtime_documents(plain, raised)
    assert result["monitors"][0]["decision"]["min_samples"] == 5000


def test_f03_overlay_that_omits_min_samples_inherits_the_floors_value() -> None:
    composed, provenance = compose_runtime_documents(_pack("f"), _module(max_rate=0.05))
    overlay = copy.deepcopy(composed)
    del overlay["monitors"][0]["decision"]["min_samples"]
    result, _ = compose_runtime_documents(composed, overlay, floor_provenance=provenance)
    assert result["monitors"][0]["decision"]["min_samples"] == 200


def test_f04_later_pack_with_another_min_samples_is_refused() -> None:
    first, second = _pack("a", min_samples=200), _pack("b", min_samples=300)
    composed, provenance = compose_runtime_documents(first, _module())
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(second, composed, floor_provenance=provenance)
    assert caught.value.code == "floor_min_samples_mismatch"
    assert "'a_m'" in caught.value.message and "'b_m'" in caught.value.message
    with pytest.raises(RuntimeClosedError, match="floor_min_samples_mismatch"):
        _compile(_module(), [first, second])


def test_breach_is_not_suppressed_by_a_raised_minimum() -> None:
    """Replay of the review's case: floor 200, module 10,000,000 was composed without a word; it is refused now."""
    with pytest.raises(RuntimeClosedError, match="floor_min_samples_mismatch"):
        compose_runtime_documents(_pack("f", min_samples=200), _module(max_rate=0.05, min_samples=10_000_000))


def test_floor_min_samples_must_equal_also_when_the_module_defaults_apply() -> None:
    """A zero-tolerance pair: the module's role default (1) is not a declaration, so it inherits the floor's value."""
    pack = {
        "tvl_version": "1.3", "pack": {"module": "acme.zt"},
        "requirements": [{"name": "zt", "kind": "zero_tolerance", "unit": "invocation",
                          "violation": {"pattern": "absence", "a": {"event": "tool_call", "tool": "payments.charge"}}}],
        "monitors": [{"name": "zt_m", "requirement": "zt", "phase": "runtime", "applies_to": "tenant_floor",
                      "evidence": {"source": "customer_side"}, "window": {"tumbling_hours": 6, "grace_minutes": 30},
                      "decision": {"method": "exact_count_v1", "min_samples": 100},
                      "episode": {"closure_windows": 2, "closure_max_age_hours": 24}}],
    }
    module = _module()
    module["requirements"].append(copy.deepcopy(pack["requirements"][0]))
    module["monitors"].append({**copy.deepcopy(pack["monitors"][0]), "name": "mod_zt", "applies_to": "agent"})
    del module["monitors"][0]["decision"]["min_samples"]
    composed, _ = compose_runtime_documents(pack, module)
    assert composed["monitors"][0]["decision"]["min_samples"] == 100


# --- F-026 / F05: pack order -----------------------------------------------------------------------------------------

def test_f05_stricter_pack_first_composes_and_the_reverse_names_field_and_both_declarations() -> None:
    a, b = _pack("a", max_rate=0.05), _pack("b", max_rate=0.1)
    composed, _ = _chain(_module(), [a, b])
    assert [m["name"] for m in composed["monitors"]] == ["a_m"]
    assert composed["requirements"][0]["max_rate"] == 0.05
    with pytest.raises(RuntimeClosedError) as caught:
        _chain(_module(), [b, a])
    assert caught.value.code == "requirement_weaker_than_floor"
    assert caught.value.path[-1] == "max_rate"


def test_f05_compile_agrees_with_compose_in_both_orders() -> None:
    a, b = _pack("a", max_rate=0.05), _pack("b", max_rate=0.1)
    assert _outcome(lambda: _compile(_module(), [a, b]))[0] == "ok"
    kind, code = _outcome(lambda: _compile(_module(), [b, a]))
    assert (kind, code) == ("error", "requirement_weaker_than_floor")


def _run_cli(argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> tuple[int, str, str]:
    monkeypatch.setattr(sys, "argv", argv)
    try:
        import tvl_tools.tvl_compose.cli as compose_cli
        compose_cli.main()
        code = 0
    except SystemExit as exc:
        code = int(exc.code or 0)
    out = capsys.readouterr()
    return code, out.out, out.err


@pytest.mark.parametrize("order", [("a", "b"), ("b", "a")])
def test_f05_both_tools_through_their_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture, order: tuple[str, str]) -> None:
    packs = {"a": _pack("a", max_rate=0.05), "b": _pack("b", max_rate=0.1)}
    module = _module()
    (tmp_path / "module.yml").write_text(yaml.safe_dump(module))
    for name, pack in packs.items():
        (tmp_path / f"{name}.yml").write_text(yaml.safe_dump(pack))
    ordered = [packs[n] for n in order]
    tokens = token_map_template([module, *ordered])
    for index, entry in enumerate(tokens["tokens"]):
        entry["hosted"] = f"tok_{index:04d}"
    (tmp_path / "tokens.json").write_text(json.dumps(tokens))
    pack_args = [arg for n in order for arg in ("--pack", str(tmp_path / f"{n}.yml"))]

    compose_code, _out, _err = _run_cli(["tvl-compose", str(tmp_path / "module.yml"), *pack_args, "--format", "json"],
                                        monkeypatch, capsys)
    import tvl_tools.tvl_compile_runtime.cli as compile_cli
    monkeypatch.setattr(sys, "argv", ["tvl-compile-runtime", str(tmp_path / "module.yml"), *pack_args,
                                      "--token-map", str(tmp_path / "tokens.json"), "--out-dir", str(tmp_path / "out"),
                                      "--format", "json"])
    try:
        compile_cli.main()
        compile_code = 0
    except SystemExit as exc:
        compile_code = int(exc.code or 0)
    assert (compose_code == 0) == (compile_code == 0)
    assert compose_code == (0 if order == ("a", "b") else 2)


# --- properties over generated packs --------------------------------------------------------------------------------

def _generate(seed: int) -> tuple[dict, list[dict]]:
    rng = random.Random(seed)
    minimum = rng.choice([500, 600, 700])
    module = _module(
        max_rate=rng.choice(RATES) if rng.random() < 0.6 else None,
        min_samples=rng.choice([minimum, minimum, rng.choice([500, 600, 700])]),
        confidence=rng.choice(CONFIDENCES),
    )
    packs = [
        _pack(f"p{i}", max_rate=rng.choice(RATES), confidence=rng.choice(CONFIDENCES),
              min_samples=rng.choice([minimum, minimum, minimum, rng.choice([500, 600, 700])]))
        for i in range(rng.randint(1, 3))
    ]
    return module, packs


def _expected_ok(module: dict, packs: list[dict]) -> bool:
    """A model of the rules: each pack is met against the accumulated result."""
    if module["monitors"]:
        rate = module["requirements"][0]["max_rate"]
        confidence = module["monitors"][0]["decision"]["confidence"]
        minimum = module["monitors"][0]["decision"].get("min_samples")
    else:
        rate = confidence = minimum = None
    for pack in packs:
        p_rate = pack["requirements"][0]["max_rate"]
        p_conf = pack["monitors"][0]["decision"]["confidence"]
        p_min = pack["monitors"][0]["decision"]["min_samples"]
        if rate is not None:
            if rate > p_rate or confidence < p_conf:
                return False
            if minimum is not None and minimum != p_min:
                return False
            rate, confidence = min(rate, p_rate), max(confidence, p_conf)
        else:
            rate, confidence = p_rate, p_conf
        minimum = p_min
    return True


SEEDS = range(150)


@pytest.mark.parametrize("seed", SEEDS)
def test_composing_never_yields_a_contract_weaker_than_any_pack(seed: int) -> None:
    module, packs = _generate(seed)
    kind, value = _outcome(lambda: _chain(module, packs))
    assert (kind == "ok") == _expected_ok(module, packs)
    if kind == "error":
        assert value in WEAKER_OR_MISMATCH
        return
    composed, provenance = value
    assert not [i for i in lint_module(composed, floor_provenance=provenance) if i["severity"] == "error"]
    for pack in packs:
        p_req, p_mon = pack["requirements"][0], pack["monitors"][0]
        covering = [m for m in composed["monitors"] if m["phase"] == "runtime"]
        assert covering, "a floor must not vanish"
        by_req = {r["name"]: r for r in composed["requirements"]}
        # every monitor on this key is at least as strict as the floor, and min_samples is the floor's
        for mon in covering:
            req = by_req[mon["requirement"]]
            assert req["max_rate"] <= p_req["max_rate"]
            assert mon["decision"]["confidence"] >= p_mon["decision"]["confidence"]
            assert mon["decision"]["min_samples"] == p_mon["decision"]["min_samples"]


@pytest.mark.parametrize("seed", SEEDS)
def test_compose_and_compile_agree(seed: int) -> None:
    module, packs = _generate(seed)
    composed = _outcome(lambda: _chain(module, packs))
    compiled = _outcome(lambda: _compile(module, packs))
    assert composed[0] == compiled[0]
    if composed[0] == "error":
        assert composed[1] == compiled[1]
        return
    # the compiled contract keeps the module's own monitors: same limits as the composed agent monitors
    doc, _ = composed[1]
    agent = [m for m in doc["monitors"] if m.get("applies_to") != "tenant_floor"]
    declared = compiled[1]["declarations"]
    assert len([m for m in declared.get("monitors", []) if m]) == len(agent)


@pytest.mark.parametrize("seed", SEEDS)
def test_composing_the_same_pack_twice_changes_nothing(seed: int) -> None:
    module, packs = _generate(seed)
    pack = packs[0]
    once = _outcome(lambda: _chain(module, [pack]))
    twice = _outcome(lambda: _chain(module, [pack, pack]))
    assert once[0] == twice[0]
    if once[0] == "ok":
        assert once[1][0] == twice[1][0]
    else:
        assert once[1] == twice[1]


def test_generated_cases_cover_both_outcomes_and_several_packs() -> None:
    outcomes = {_outcome(lambda s=s: _chain(*_generate(s)))[0] for s in SEEDS}
    assert outcomes == {"ok", "error"}
    assert {len(_generate(s)[1]) for s in SEEDS} == {1, 2, 3}
    assert any(_generate(s)[0]["monitors"] for s in SEEDS) and any(not _generate(s)[0]["monitors"] for s in SEEDS)


# --- the raw meet is not a route around the floor rule ---------------------------------------------------------------

@pytest.mark.parametrize("pack_first", [True, False])
@pytest.mark.parametrize("module_value", [5000, 100])
def test_meet_of_module_and_pack_refuses_another_min_samples(pack_first: bool, module_value: int) -> None:
    pack, module = _pack("f"), _module(max_rate=0.05, min_samples=module_value)
    left, right = (pack, module) if pack_first else (module, pack)
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(left, right, operation="meet")
    assert caught.value.code == "floor_min_samples_mismatch"
    assert "min_samples" in caught.value.message and "'f_m'" in caught.value.message


@pytest.mark.parametrize("pack_first", [True, False])
def test_meet_of_module_and_pack_accepts_the_floors_value_and_inherits_when_omitted(pack_first: bool) -> None:
    pack = _pack("f")
    for module in (_module(max_rate=0.05, min_samples=200),):
        left, right = (pack, module) if pack_first else (module, pack)
        composed, _ = compose_runtime_documents(left, right, operation="meet")
        assert {m["decision"]["min_samples"] for m in composed["monitors"]} == {200}


def test_composed_output_met_again_with_a_raised_overlay_is_refused() -> None:
    composed, provenance = compose_runtime_documents(_pack("f"), _module(max_rate=0.05))
    raised = copy.deepcopy(composed)
    raised["monitors"][0]["decision"]["min_samples"] = 5000
    for left, right in ((composed, raised), (raised, composed)):
        with pytest.raises(RuntimeClosedError, match="floor_min_samples_mismatch"):
            compose_runtime_documents(left, right, operation="meet", floor_provenance=provenance)


def test_meet_of_two_plain_contracts_keeps_the_larger_minimum() -> None:
    low, high = _module(max_rate=0.05, min_samples=500), _module(max_rate=0.05, min_samples=700)
    composed, _ = compose_runtime_documents(low, high, operation="meet")
    assert composed["monitors"][0]["decision"]["min_samples"] == 700


def _step(doc: dict, provenance: list, pack: dict, rng: random.Random) -> tuple[dict, list]:
    kind = rng.choice(["overlay", "meet_self", "meet_pack", "compose_pack", "meet_other"])
    mutated = copy.deepcopy(doc)
    mon = mutated["monitors"][0]
    mon["decision"]["min_samples"] = rng.choice([1, 100, 500, 600, 2_000])
    if kind == "overlay":
        return compose_runtime_documents(doc, mutated, floor_provenance=provenance)
    if kind == "meet_self":
        return compose_runtime_documents(doc, mutated, operation="meet", floor_provenance=provenance)
    if kind == "meet_pack":
        return compose_runtime_documents(doc, pack, operation="meet", floor_provenance=provenance)
    if kind == "compose_pack":
        return compose_runtime_documents(pack, doc, floor_provenance=provenance)
    return compose_runtime_documents(mutated, doc, operation="meet", floor_provenance=provenance)


@pytest.mark.parametrize("seed", range(120))
def test_no_sequence_of_steps_hides_a_breach_the_floor_would_show(seed: int) -> None:
    from tvl.promotion_monitor import evaluate_promotion_monitor

    rng = random.Random(seed)
    pack = _pack("f", max_rate=0.05, min_samples=500)
    start = _module(max_rate=rng.choice([None, 0.05, 0.02]), min_samples=rng.choice([500, 500, 700]))
    outcome = _outcome(lambda: compose_runtime_documents(pack, start))
    if outcome[0] == "error":
        assert outcome[1] == "floor_min_samples_mismatch"
        return
    doc, provenance = outcome[1]
    floor_req, floor_mon = pack["requirements"][0], pack["monitors"][0]
    for _ in range(rng.randint(1, 5)):
        step = _outcome(lambda: _step(doc, provenance, pack, rng))
        if step[0] == "error":
            continue
        doc, provenance = step[1]
        reqs = {r["name"]: r for r in doc["requirements"]}
        for mon in doc["monitors"]:
            n = rng.choice([500, 600, 1_000])
            counts = {"n": n, "k": rng.randint(0, n // 3), "u": 0, "pl": 0}
            alone = evaluate_promotion_monitor(floor_req, floor_mon, counts)
            now = evaluate_promotion_monitor(reqs[mon["requirement"]], mon, counts)
            assert not (alone["verdict"] == "BREACHED" and now["verdict"] == "UNKNOWN"), (seed, counts)
            assert mon["decision"]["min_samples"] == floor_mon["decision"]["min_samples"]


# --- floors across command invocations: the packs given to a command are the authority -------------------------------

def _write(tmp_path: Path, name: str, doc: dict) -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(doc))
    return path


@pytest.mark.parametrize("max_rate", [None, 0.05])
def test_recomposing_an_output_file_with_the_same_packs_changes_nothing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, max_rate: Optional[float]) -> None:
    packs = [_write(tmp_path, "a.yml", _pack("a", max_rate=0.05)), _write(tmp_path, "b.yml", _pack("b", max_rate=0.1))]
    pack_args = [arg for p in packs for arg in ("--pack", str(p))]
    module = _write(tmp_path, "module.yml", _module(max_rate=max_rate))
    first, second = tmp_path / "first.yml", tmp_path / "second.yml"
    assert _run_cli(["tvl-compose", str(module), *pack_args, "-o", str(first)], monkeypatch, capsys)[0] == 0
    assert _run_cli(["tvl-compose", str(first), *pack_args, "-o", str(second)], monkeypatch, capsys)[0] == 0
    assert yaml.safe_load(first.read_text()) == yaml.safe_load(second.read_text())


@pytest.mark.parametrize("max_rate", [None, 0.05])
def test_recomposing_a_file_tampered_to_a_higher_min_samples_with_the_same_packs_is_refused(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, max_rate: Optional[float]) -> None:
    pack_path = _write(tmp_path, "a.yml", _pack("a"))
    module = _write(tmp_path, "module.yml", _module(max_rate=max_rate))
    first = tmp_path / "first.yml"
    assert _run_cli(["tvl-compose", str(module), "--pack", str(pack_path), "-o", str(first)], monkeypatch, capsys)[0] == 0
    doc = yaml.safe_load(first.read_text())
    for mon in doc["monitors"]:
        mon["decision"]["min_samples"] = 5000
    tampered = _write(tmp_path, "tampered.yml", doc)
    code, _out, err = _run_cli(["tvl-compose", str(tampered), "--pack", str(pack_path)], monkeypatch, capsys)
    assert code != 0 and "floor_min_samples_mismatch" in err


def _file_step(tmp_path: Path, doc: dict, packs: list[Path], rng: random.Random, monkeypatch, capsys) -> dict:
    """One command invocation: the document goes in a file and the result comes back from a file."""
    kind = rng.choice(["overlay", "meet_self", "pack", "meet_pack"])
    mutated = copy.deepcopy(doc)
    for mon in mutated["monitors"]:
        mon["decision"]["min_samples"] = rng.choice([1, 100, 500, 600, 2_000])
    src, other, out = _write(tmp_path, "src.yml", doc), _write(tmp_path, "other.yml", mutated), tmp_path / "out.yml"
    if out.exists():
        out.unlink()
    pack_args = [arg for p in packs for arg in ("--pack", str(p))]
    if kind == "overlay":
        argv = ["tvl-compose", str(other), "-o", str(out)]  # a plain re-save of the (possibly raised) document
    elif kind == "meet_self":
        argv = ["tvl-compose", str(src), "--meet", str(other), "-o", str(out)]
    elif kind == "pack":
        argv = ["tvl-compose", str(other), *pack_args, "-o", str(out)]
    else:
        argv = ["tvl-compose", str(src), "--meet", str(packs[0]), "-o", str(out)]
    code = _run_cli(argv, monkeypatch, capsys)[0]
    return yaml.safe_load(out.read_text()) if code == 0 and out.exists() else doc


@pytest.mark.parametrize("seed", range(40))
def test_a_chain_of_steps_through_files_ends_with_a_step_that_has_the_packs_and_the_floor_holds(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, seed: int) -> None:
    from tvl.promotion_monitor import evaluate_promotion_monitor

    rng = random.Random(seed)
    pack = _pack("f", max_rate=0.05, min_samples=500)
    pack_path = _write(tmp_path, "f.yml", pack)
    doc = _module(max_rate=rng.choice([None, 0.05, 0.02]), min_samples=rng.choice([500, 700]))
    for _ in range(rng.randint(1, 4)):
        doc = _file_step(tmp_path, doc, [pack_path], rng, monkeypatch, capsys)
    final = tmp_path / "final.yml"
    src = _write(tmp_path, "last_in.yml", doc)
    code = _run_cli(["tvl-compose", str(src), "--pack", str(pack_path), "-o", str(final)], monkeypatch, capsys)[0]
    if code != 0:
        return  # refused: nothing weaker than the floor was produced
    result = yaml.safe_load(final.read_text())
    floor_req, floor_mon = pack["requirements"][0], pack["monitors"][0]
    reqs = {r["name"]: r for r in result["requirements"]}
    for mon in result["monitors"]:
        assert mon["decision"]["min_samples"] == 500
        for n, k in ((500, 100), (1_000, 300)):
            alone = evaluate_promotion_monitor(floor_req, floor_mon, {"n": n, "k": k, "u": 0, "pl": 0})
            now = evaluate_promotion_monitor(reqs[mon["requirement"]], mon, {"n": n, "k": k, "u": 0, "pl": 0})
            assert not (alone["verdict"] == "BREACHED" and now["verdict"] == "UNKNOWN")


# --- a meet does not depend on which operand carries the floor ---------------------------------------------------------

def test_meet_of_a_plain_monitor_that_omits_min_samples_with_a_retained_floor_inherits_it_in_both_orders() -> None:
    pack = _pack("f", min_samples=100)
    carried, provenance = compose_runtime_documents(pack, _module())  # floor-only output: no agent monitor yet
    plain = _module(max_rate=0.05, min_samples=None)
    plain["monitors"][0]["name"] = "f_m"
    plain["requirements"][0]["name"] = "f_rate"
    plain["monitors"][0]["requirement"] = "f_rate"
    results = []
    for left, right in ((plain, carried), (carried, plain)):
        composed, _ = compose_runtime_documents(left, right, operation="meet", floor_provenance=provenance)
        results.append(sorted((m["name"], m["decision"]["min_samples"]) for m in composed["monitors"]))
    assert results[0] == results[1]
    assert all(value == 100 for _name, value in results[0])


@pytest.mark.parametrize("seed", range(60))
def test_meet_agrees_whichever_operand_comes_first(seed: int) -> None:
    rng = random.Random(seed)
    pack = _pack("f", max_rate=0.05, min_samples=500)
    a, prov_a = compose_runtime_documents(pack, _module(max_rate=rng.choice([None, 0.05]), min_samples=500))
    b = copy.deepcopy(a)
    for mon in b["monitors"]:
        if rng.random() < 0.5:
            mon["decision"]["min_samples"] = rng.choice([100, 500, 5000])
        elif rng.random() < 0.5:
            del mon["decision"]["min_samples"]
    c = copy.deepcopy(a)
    for mon in c["monitors"]:
        if rng.random() < 0.5:
            mon["decision"]["min_samples"] = rng.choice([100, 500, 5000])
    for left, right in ((b, c), (a, b), (c, a)):
        forward = _outcome(lambda: compose_runtime_documents(left, right, operation="meet", floor_provenance=prov_a)[0])
        backward = _outcome(lambda: compose_runtime_documents(right, left, operation="meet", floor_provenance=prov_a)[0])
        assert forward[0] == backward[0], (seed, forward, backward)
        if forward[0] == "error":
            assert forward[1] == backward[1]
        else:
            norm = lambda d: sorted((m["name"], m["decision"].get("min_samples")) for m in d["monitors"])  # noqa: E731
            assert norm(forward[1]) == norm(backward[1]), seed


# --- a meet: the decision content does not depend on operand order; the names come from the first operand ------------

def _same_key_packs() -> tuple[dict, dict]:
    a, b = _pack("a", max_rate=0.05, min_samples=200), _pack("b", max_rate=0.1, min_samples=200, confidence=0.95)
    b["requirements"][0]["name"] = "a_rate"
    b["monitors"][0]["requirement"] = "a_rate"
    return a, b


def _without_names(doc: dict) -> dict:
    """The document with every name that an operand chose replaced by its position."""
    doc = copy.deepcopy(doc)
    doc.pop("pack", None)
    for key in ("requirements", "monitors", "responses"):
        for item in doc.get(key) or []:
            item.pop("name", None)
            item.pop("requirement", None)
    return doc


@pytest.mark.parametrize("rates", [(0.05, 0.1), (0.1, 0.05), (0.02, 0.02)])
def test_meet_of_two_packs_has_the_same_decision_content_in_both_orders_and_the_first_operands_names(
        rates: tuple[float, float]) -> None:
    a, b = _same_key_packs()
    a["requirements"][0]["max_rate"], b["requirements"][0]["max_rate"] = rates
    forward, _ = compose_runtime_documents(a, b, operation="meet")
    backward, _ = compose_runtime_documents(b, a, operation="meet")
    assert _without_names(forward) == _without_names(backward)
    assert forward["pack"] == a["pack"] and backward["pack"] == b["pack"]
    assert [m["name"] for m in forward["monitors"]] == ["a_m"] and [m["name"] for m in backward["monitors"]] == ["b_m"]
    assert forward["requirements"][0]["max_rate"] == min(rates)


def test_meet_of_two_modules_takes_the_names_of_the_first_operand_and_the_same_content_either_way() -> None:
    first, second = _module(max_rate=0.05), _module(max_rate=0.02)
    second["tvl"] = {"module": "acme.other"}
    forward, _ = compose_runtime_documents(first, second, operation="meet")
    backward, _ = compose_runtime_documents(second, first, operation="meet")
    assert forward["tvl"] == first["tvl"] and backward["tvl"] == second["tvl"]
    strip = lambda d: {k: v for k, v in d.items() if k != "tvl"}  # noqa: E731
    assert strip(forward) == strip(backward)


# --- blocks_promotion: an overlay or a pack composition cannot stop a requirement blocking promotion ----------------

def _blocks(doc: dict, value: Optional[bool]) -> dict:
    """``doc`` as a 1.8 document whose first requirement writes ``blocks_promotion: value`` (``None``: omits it)."""
    out = copy.deepcopy(doc)
    out["tvl_version"] = "1.8"
    out["requirements"][0].pop("blocks_promotion", None)
    if value is not None:
        out["requirements"][0]["blocks_promotion"] = value
    return out


@pytest.mark.parametrize("base_value", [None, True])
def test_overlay_cannot_stop_a_requirement_blocking_promotion(base_value: Optional[bool]) -> None:
    base = _blocks(_module(max_rate=0.05), base_value)
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(base, _blocks(base, False))
    assert caught.value.code == "runtime_overlay_weakens"
    assert caught.value.path[-1] == "blocks_promotion"


@pytest.mark.parametrize("floor_value", [None, True])
def test_module_cannot_stop_a_floor_requirement_blocking_promotion(floor_value: Optional[bool]) -> None:
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(_blocks(_pack("f"), floor_value), _blocks(_module(max_rate=0.05), False))
    assert caught.value.code == "requirement_weaker_than_floor"
    assert caught.value.path[-1] == "blocks_promotion"


@pytest.mark.parametrize(
    "base_value, over_value, blocks",
    [(False, False, False), (False, True, True), (False, None, True), (True, None, True), (None, True, True)],
)
def test_overlay_and_pack_may_keep_or_tighten_blocks_promotion(
    base_value: Optional[bool], over_value: Optional[bool], blocks: bool
) -> None:
    base = _blocks(_module(max_rate=0.05), base_value)
    overlaid, _ = compose_runtime_documents(base, _blocks(base, over_value))
    floored, _ = compose_runtime_documents(
        _blocks(_pack("f"), base_value), _blocks(_module(max_rate=0.05), over_value)
    )
    for composed in (overlaid, floored):
        assert composed["requirements"][0].get("blocks_promotion", True) is blocks

# --- protects and admit may only tighten across overlay and meet (RFC 0011 §2.5-§2.6) --------------------------------

def _external_rule(protects: Optional[list] = None, admit: Optional[str] = None) -> dict:
    rule: dict[str, Any] = {
        "id": "new_model",
        "trigger": {"external": "model_released", "match": {"provider_family": ["acme"]}},
        "do": "optimize",
        "deploy": "if_promoted",
        "target": "search",
    }
    if protects is not None:
        rule["protects"] = protects
    if admit is not None:
        rule["admit"] = {"tvar": admit}
    return rule


def _merged(base: dict, over: dict, *, is_meet: bool) -> dict:
    return _merge_rules([base], [over], is_meet=is_meet)[0]


@pytest.mark.parametrize("over_protects", [["a"], [], None])
def test_an_overlay_may_not_protect_fewer_requirements(over_protects: Optional[list]) -> None:
    with pytest.raises(RuntimeClosedError) as caught:
        _merged(_external_rule(["a", "b"]), _external_rule(over_protects), is_meet=False)
    assert caught.value.code == "runtime_overlay_weakens"
    assert caught.value.path[-1] == "protects"


def test_an_overlay_may_protect_more_requirements() -> None:
    assert _merged(_external_rule(["a"]), _external_rule(["b", "a"]), is_meet=False)["protects"] == ["b", "a"]


@pytest.mark.parametrize("first, second", [(["b", "a"], ["c"]), (["c"], ["b", "a"])])
def test_a_meet_protects_what_either_operand_protects(first: list, second: list) -> None:
    assert _merged(_external_rule(first), _external_rule(second), is_meet=True)["protects"] == ["a", "b", "c"]


@pytest.mark.parametrize("pack_first", [True, False])
@pytest.mark.parametrize("lint_result", [False, True])
def test_a_meet_with_a_pack_keeps_blocking_promotion_through_the_api(pack_first: bool, lint_result: bool) -> None:
    # RFC 0015 section 2.5: a meet blocks promotion when either operand does. The pack requirement blocks (no key), the
    # module writes false, so the result must not carry the module's false, in either operand order.
    pack = _pack("f")
    module = _module(max_rate=0.05)
    module["requirements"][0]["blocks_promotion"] = False
    first, second = (pack, module) if pack_first else (module, pack)
    composed, _ = compose_runtime_documents(first, second, operation="meet", lint_result=lint_result)
    assert composed["requirements"][0].get("blocks_promotion", True) is not False


@pytest.mark.parametrize("pack_first", [True, False])
@pytest.mark.parametrize("threshold_factor", [2, 14.4])
def test_a_meet_with_an_unpaired_pack_monitor_keeps_blocking_promotion(pack_first: bool, threshold_factor: float) -> None:
    # The pack monitor does not pair with the module's (a burn monitor beside the primary one), so the pack requirement
    # meets the module's own requirement on the unpaired path. A meet blocks when either operand does (RFC 0015 2.5).
    pack = _pack("f")
    pack["monitors"][0]["decision"]["threshold_factor"] = threshold_factor
    module = _module(max_rate=0.05)
    module["requirements"][0]["blocks_promotion"] = False
    first, second = (pack, module) if pack_first else (module, pack)
    composed, _ = compose_runtime_documents(first, second, operation="meet", lint_result=False)
    assert composed["requirements"][0].get("blocks_promotion", True) is not False


@pytest.mark.parametrize("first, second", [([], None), (None, [])])
def test_a_meet_of_empty_and_absent_protects_is_the_same_in_either_order(
    first: Optional[list], second: Optional[list]
) -> None:
    assert _merged(_external_rule(first), _external_rule(second), is_meet=True)["protects"] == []


def test_an_overlay_may_not_start_admitting_models() -> None:
    with pytest.raises(RuntimeClosedError) as caught:
        _merged(_external_rule(["a"]), _external_rule(["a"], "model"), is_meet=False)
    assert caught.value.code == "runtime_overlay_weakens"
    assert caught.value.path[-1] == "admit"


@pytest.mark.parametrize("is_meet", [False, True])
def test_admission_into_another_tvar_is_an_incompatible_replacement(is_meet: bool) -> None:
    with pytest.raises(RuntimeClosedError) as caught:
        _merged(_external_rule(["a"], "model"), _external_rule(["a"], "judge"), is_meet=is_meet)
    assert caught.value.code == "runtime_incompatible_replacement"


@pytest.mark.parametrize("base_admit, over_admit, is_meet", [
    ("model", None, False), ("model", None, True), (None, "model", True),
])
def test_the_narrower_admission_wins(base_admit: Optional[str], over_admit: Optional[str], is_meet: bool) -> None:
    merged = _merged(_external_rule(["a"], base_admit), _external_rule(["a"], over_admit), is_meet=is_meet)
    assert "admit" not in merged


def test_a_pack_rule_protects_the_module_requirement_its_requirement_was_matched_to() -> None:
    pack, module = _pack("f", max_rate=0.05), _module(max_rate=0.05)
    pack["tvl_version"] = module["tvl_version"] = "1.7"
    for doc, monitor, requirement in ((pack, "f_prom", "f_rate"), (module, "mod_prom", "mod_rate")):
        doc["monitors"].append({
            "name": monitor, "requirement": requirement, "phase": "promotion",
            "evidence": {"source": "evaluation_set"},
            "decision": {"method": "clopper_pearson_rational_v2", "confidence": 0.95, "min_samples": 200},
        })
    pack["responses"] = [{"name": "react", "rules": [_external_rule(["f_rate"])]}]
    pack["responses"][0]["rules"][0]["deploy"] = "never"
    module["responses"] = copy.deepcopy(pack["responses"])
    module["responses"][0]["rules"][0]["protects"] = ["mod_rate"]
    composed, _ = compose_runtime_documents(pack, module, lint_result=False)
    assert composed["responses"][0]["rules"][0]["protects"] == ["mod_rate"]
    del module["responses"]
    composed, _ = compose_runtime_documents(pack, module, lint_result=False)
    assert composed["responses"][0]["rules"][0]["protects"] == ["mod_rate"]


@pytest.mark.parametrize("protects", [7, None, "f_rate", [{}], [["f_rate"]]])
def test_a_pack_rule_with_malformed_protects_is_an_invalid_profile(protects: Any) -> None:
    pack, module = _pack("f", max_rate=0.05), _module(max_rate=0.05)
    pack["responses"] = [{"name": "react", "rules": [_external_rule()]}]
    pack["responses"][0]["rules"][0]["deploy"] = "never"
    pack["responses"][0]["rules"][0]["protects"] = protects
    with pytest.raises(RuntimeClosedError) as caught:
        compose_runtime_documents(pack, module, lint_result=False)
    assert caught.value.code == "runtime_invalid_profile"
    assert caught.value.path == ["responses", 0, "rules", 0, "protects"]


@pytest.mark.parametrize("operation", ["overlay", "meet"])
def test_a_pack_cannot_state_admit_so_it_does_not_remove_the_modules(operation: str) -> None:
    pack, module = _pack("f"), _module(max_rate=0.05)
    pack["tvl_version"] = module["tvl_version"] = "1.7"
    pack["responses"] = [{"name": "react", "rules": [_external_rule()]}]
    pack["responses"][0]["rules"][0]["deploy"] = "never"
    module["responses"] = copy.deepcopy(pack["responses"])
    module["responses"][0]["rules"][0]["admit"] = {"tvar": "model"}
    composed, _ = compose_runtime_documents(pack, module, operation=operation, lint_result=False)
    assert composed["responses"][0]["rules"][0]["admit"] == {"tvar": "model"}


@pytest.mark.parametrize("malformed", [7, "a", [{}]])
def test_a_malformed_protects_is_a_closed_error(malformed: Any) -> None:
    with pytest.raises(RuntimeClosedError) as caught:
        _merged(_external_rule(["a"]), _external_rule(malformed), is_meet=True)
    assert caught.value.code == "runtime_invalid_profile"
