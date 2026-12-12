"""Property test of composition: random modules, packs, overlays and meets through the real command lines.

Every case is built from one or two modules, zero to three packs and an overlay or not, with every requirement kind,
numbers beyond 2**53, decimals of more than 17 digits and different names for the same floor. The judgements are
written here from RFC 0003 section 9 and RFC 0015 sections 2.5 and 2.8, not taken from the product:

(a) an accepted result satisfies every pack given;
(b) the written file composed again with the same packs is accepted and equal, and compiles with them;
(c) every requirement, monitor, response rule, constraint and objective of every input is in the result, or is
    replaced by one at least as strict, or the command refused;
(d) the order of the packs changes names only, and the operands of a meet change names and nothing else: the emitted
    lists are compared in their order after the names are replaced by positions, never as sets;
(e) a module that composes with the packs compiles with them to the contract of the composed file;
(f) a requirement, response or rule the module wrote, including a response that watches a monitor of a floor, is
    in the contract compiled with the packs.

The cases include a minimum number of samples left out where a floor supplies it, two-pack meets, requirement names
shared with a pack, burn monitors, modules that declare no version, and requirements that differ in
``blocks_promotion``. The seed is fixed. ``CHUNKS`` chunks of ``CASES_PER_CHUNK`` cases make the 3200 cases; each chunk
must accept and refuse a real share of its cases, so that neither side is trivial.
"""

from __future__ import annotations

import copy
import io
import json
import random
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Optional

import pytest
import yaml

import tvl_tools.tvl_compile_runtime.cli as compile_cli
import tvl_tools.tvl_compose.cli as compose_cli
from tvl.lints import lint_module, lint_pack
from tvl.runtime_projection import token_map_template
from tvl.yaml_safe import safe_load

SEED = 20261212
CHUNKS = 32
CASES_PER_CHUNK = 100
BIG_INTS = [2 ** 53 + 1, 2 ** 53 + 3, 2 ** 60 + 7, 10 ** 20 + 1, 9007199254740993]
LONG_DECIMALS = ["0.100000000000000001", "0.30000000000000000001", "2.5"]  # the domain of x: exact, not binary64
RATES = [0.02, 0.05, 0.08, 0.1]
CONFIDENCES = [0.9, 0.95, 0.99]
UNRESOLVED = [0.02, 0.05]
SMALL_BOUNDS = [5, 80, 100, 0.5, 12.25]
TAGS = ["a", "b", "c"]
LEX = re.compile(r"'?LEX:([0-9.eE+-]+)'?")


# --- generating documents ---------------------------------------------------------------------------------------------

def _decision(p: dict) -> dict:
    decision = {"method": "clopper_pearson_rational_v2", "confidence": p["confidence"], "false_alarm_budget": 0.05,
                "horizon_days": 30, "min_samples": p["min_samples"], "max_unresolved_fraction": p["unresolved"]}
    if p.get("omit_min"):
        del decision["min_samples"]  # left out: a floor supplies it (RFC 0015 section 2.5)
    if p.get("omit_fraction"):
        del decision["max_unresolved_fraction"]
    return decision


def _primary(name: str, req: str, applies_to: str, decision: dict, episode: dict, source: str = "customer_side") -> dict:
    return {"name": name, "requirement": req, "phase": "runtime", "applies_to": applies_to,
            "evidence": {"source": source, "deployment_environment": "production"},
            "window": {"tumbling_hours": 6, "grace_minutes": 30}, "decision": decision, "episode": episode}


def _slot(tag: str, slot: tuple, p: dict, applies_to: str) -> tuple[list[dict], list[dict]]:
    """The requirement(s) and monitor(s) of one slot of floor, with names from ``tag``."""
    kind = slot[0]
    episode = {"closure_windows": p["windows"], "closure_max_age_hours": p["age"]}
    if kind == "rate":
        req = {"name": f"{tag}_r{slot[1]}", "kind": "rate_bound", "unit": "invocation",
               "violation": {"metric": "wall_clock_latency_ms", "exceeds": slot[1]}, "max_rate": p["max_rate"]}
        if "blocks" in p:
            req["blocks_promotion"] = p["blocks"]
        return [req], [_primary(f"{tag}_m{slot[1]}", req["name"], applies_to, _decision(p), episode)]
    if kind == "burn":  # a second monitor of the rate requirement of the same slot
        decision = _decision(p)
        del decision["confidence"]
        decision["threshold_factor"] = 2
        mon = {"name": f"{tag}_bm{slot[1]}", "requirement": f"{tag}_r{slot[1]}", "phase": "runtime", "applies_to": applies_to,
               "evidence": {"source": "customer_side", "deployment_environment": "production"},
               "window": {"tumbling_hours": 6, "grace_minutes": 30}, "decision": decision}
        return [], [mon]
    if kind == "zero":
        req = {"name": f"{tag}_z{slot[1]}", "kind": "zero_tolerance", "unit": "trace",
               "violation": {"pattern": "absence", "a": {"event": slot[1]}}}
        if "blocks" in p:
            req["blocks_promotion"] = p["blocks"]
        decision = {"method": "exact_count_v1"}
        if p.get("zero_min") is not None:
            decision["min_samples"] = p["zero_min"]
        return [req], [_primary(f"{tag}_zm{slot[1]}", req["name"], applies_to, decision, episode)]
    if kind == "agg":
        direction, digest = slot[1], slot[2]
        req = {"name": f"{tag}_g{direction}{digest}", "kind": "aggregate_bound", "unit": "invocation",
               "aggregate": {"op": "sum", "metric": "cost_usd", "source_digest": digest * 64},
               "bound": {direction: p["bound"]}}
        mon = _primary(f"{tag}_gm{direction}{digest}", req["name"], applies_to, {"method": "exact_aggregate_v1"},
                       {"closure_windows": 2, "closure_max_age_hours": 72})
        mon["window"] = {"tumbling_hours": 24, "grace_minutes": 30}
        return [req], [mon]
    if kind in {"rec", "live"}:
        of = f"{tag}_m{slot[1]}"
        if kind == "rec":
            req = {"name": f"{tag}_rec{slot[1]}", "kind": "recovery_time", "unit": "episode", "of": of,
                   "within_hours": p["within"]}
            source = "episodes"
        else:
            req = {"name": f"{tag}_live{slot[1]}", "kind": "evidence_liveness", "unit": "window", "of": of,
                   "max_stale_windows": p["stale"]}
            source = "windows"
        mon = {"name": f"{tag}_om_{req['name']}", "requirement": req["name"], "phase": "runtime", "applies_to": applies_to,
               "evidence": {"source": source}, "decision": {"method": "exact_count_v1"}}
        return [req], [mon]
    raise AssertionError(kind)


ALL_SLOTS: list[tuple] = (
    [("rate", e) for e in (1000, 2000, 3000)]
    + [("zero", ev) for ev in ("error", "handoff")]
    + [("agg", d, g) for d in ("lte", "gte") for g in ("a", "b")]
)


def _floor_params(rng: random.Random) -> dict:
    return {"max_rate": rng.choice(RATES), "confidence": rng.choice(CONFIDENCES), "unresolved": rng.choice(UNRESOLVED),
            "windows": rng.choice([2, 3]), "age": rng.choice([24, 36]), "min_samples": 200,
            "zero_min": rng.choice([None, 1]), "bound": rng.choice(SMALL_BOUNDS + BIG_INTS),
            "within": rng.choice([24, 36, 48]), "stale": rng.choice([1, 2, 3])}


def _tighter_or_random(rng: random.Random, floor: dict, strict: bool) -> dict:
    """Parameters at least as strict as ``floor`` (``strict``), or drawn freely."""
    p = _floor_params(rng)
    if strict:
        p["max_rate"] = min(floor["max_rate"], p["max_rate"]) if rng.random() < 0.5 else floor["max_rate"]
        p["confidence"] = max(floor["confidence"], p["confidence"]) if rng.random() < 0.5 else floor["confidence"]
        p["unresolved"] = min(floor["unresolved"], p["unresolved"]) if rng.random() < 0.1 else floor["unresolved"]
        p["windows"] = max(floor["windows"], p["windows"]) if rng.random() < 0.5 else floor["windows"]
        p["age"] = min(floor["age"], p["age"]) if rng.random() < 0.5 else floor["age"]
        p["within"] = min(floor["within"], p["within"]) if rng.random() < 0.5 else floor["within"]
        p["stale"] = min(floor["stale"], p["stale"]) if rng.random() < 0.5 else floor["stale"]
        p["bound"] = floor["bound"]
        p["bound_stricter"] = rng.random() < 0.4
    p["min_samples"] = floor["min_samples"] if rng.random() < 0.9 else rng.choice([200, 300])
    return p


def _slot_params(rng: random.Random, floors: dict, slot: tuple, strict: bool) -> dict:
    floor = floors[slot]
    p = _tighter_or_random(rng, floor, strict)
    if slot[0] == "agg" and strict and p.pop("bound_stricter", False):
        # one step stricter than the floor on the same exact scale: lte lower, gte higher
        step = 1 if isinstance(floor["bound"], int) else Fraction(1, 4)
        low = isinstance(floor["bound"], int)
        if slot[1] == "lte":
            p["bound"] = floor["bound"] - step if low else float(Fraction(str(floor["bound"])) - step)
        else:
            p["bound"] = floor["bound"] + step if low else float(Fraction(str(floor["bound"])) + step)
        if not low and p["bound"] <= 0:
            p["bound"] = floor["bound"]
    p.pop("bound_stricter", None)
    return p


def _structural_atoms() -> list[tuple]:
    return [("eq", "model", "'small'"), ("eq", "model", "'large'"), ("eq", "n", "1"), ("eq", "n", "2"),
            ("eq", "n", "3"), ("eq", "x", LONG_DECIMALS[0]), ("eq", "x", LONG_DECIMALS[1])]


def _random_ast(rng: random.Random, depth: int = 0) -> tuple:
    if depth >= 2 or rng.random() < 0.35:
        return rng.choice(_structural_atoms())
    op = rng.choice(["=>", "=>", "or", "and", "not"])
    if op == "not":
        return ("not", _random_ast(rng, depth + 1))
    return (op, _random_ast(rng, depth + 1), _random_ast(rng, depth + 1))


_PREC = {"=>": 0, "or": 1, "and": 2, "not": 3, "eq": 4}


def _render(ast: tuple, rng: random.Random) -> str:
    """One of many ways to write ``ast`` (spacing and redundant parentheses vary; the structure does not)."""
    sp = lambda: rng.choice([" ", " ", "  "])  # noqa: E731
    if ast[0] == "eq":
        return f"{ast[1]}{sp()}={sp()}{ast[2]}"
    if ast[0] == "not":
        inner = _render(ast[1], rng)
        return f"not{sp()}{inner}" if ast[1][0] == "eq" else f"not{sp()}({inner})"
    op, left, right = ast
    texts = []
    for side, child in (("l", left), ("r", right)):
        text = _render(child, rng)
        needs = _PREC[child[0]] < _PREC[op] or (_PREC[child[0]] == _PREC[op] and (side == "l" if op == "=>" else side == "r"))
        texts.append(f"({text})" if needs or rng.random() < 0.2 else text)
    return f"{texts[0]}{sp()}{op}{sp()}{texts[1]}"


def _clause(ast: tuple, rng: random.Random) -> dict:
    if ast[0] == "=>" and rng.random() < 0.5:
        return {"when": _render(ast[1], rng), "then": _render(ast[2], rng)}
    return {"expr": _render(ast, rng)}


def _response(tag: str, mon_name: str, severity: str) -> dict:
    return {"name": f"{tag}_resp", "rules": [{"id": "r1", "trigger": {"monitor": mon_name, "event": "episode_opened"},
                                               "do": "notify", "severity": severity}]}


def _module_doc(rng: random.Random, tag: str, floors: dict, strict: bool, asts: list[tuple], version: str) -> dict:
    doc: dict[str, Any] = {
        "tvl": {"module": f"acme.mod_{tag}"}, "tvl_version": version,
        "environment": {"snapshot_id": "2026-10-16T00:00:00Z"}, "evaluation_set": {"dataset": "bot_eval"},
        "tvars": [{"name": "model", "type": "enum[str]", "domain": ["small", "large"]},
                  {"name": "n", "type": "enum[int]", "domain": [1, 2, 3]},
                  {"name": "x", "type": "enum[float]", "domain": [f"LEX:{t}" for t in LONG_DECIMALS]}],
        "objectives": [{"name": "quality", "direction": "maximize"}],
        "promotion_policy": {"dominance": "epsilon_pareto", "alpha": 0.05, "min_effect": {"quality": 0.02}},
        "requirements": [], "monitors": [],
    }
    slots = [s for s in ALL_SLOTS if rng.random() < 0.45]
    for slot in list(slots):
        if slot[0] == "rate":
            for extra in ("rec", "live", "burn"):
                if rng.random() < (0.3 if extra != "burn" else 0.25):
                    slots.append((extra, slot[1]))
    first_primary = None
    for slot in slots:
        params = _slot_params(rng, floors, ("rate", slot[1]) if slot[0] in {"rec", "live", "burn"} else slot, strict)
        params["omit_min"] = rng.random() < 0.3
        params["omit_fraction"] = rng.random() < 0.3
        if version == "1.9" and slot[0] in {"rate", "zero"} and rng.random() < 0.5:
            params["blocks"] = rng.choice([True, False])
        reqs, mons = _slot(tag, slot, params, "agent")
        doc["requirements"] += reqs
        doc["monitors"] += mons
        if first_primary is None and slot[0] in {"rate", "agg", "zero"}:
            first_primary = mons[0]["name"]
    if asts:
        doc["constraints"] = {"structural": [_clause(a, rng) for a in asts]}
    if first_primary is not None and rng.random() < 0.5:
        doc["responses"] = [_response(tag, first_primary, rng.choice(["warning", "critical"]))]
    return doc


def _pack_doc(rng: random.Random, tag: str, floors: dict, version: str) -> dict:
    pack: dict[str, Any] = {"tvl_version": version, "pack": {"module": f"acme.floors_{tag}"}, "requirements": [], "monitors": []}
    slots = [s for s in ALL_SLOTS if rng.random() < 0.4] or [("rate", 2000)]
    for slot in list(slots):
        if slot[0] == "rate":
            for extra in ("rec", "live", "burn"):
                if rng.random() < 0.25:
                    slots.append((extra, slot[1]))
    first_primary = None
    for slot in slots:
        key = ("rate", slot[1]) if slot[0] in {"rec", "live", "burn"} else slot
        if slot[0] in {"rec", "live", "burn"} and ("rate", slot[1]) not in slots:
            continue  # an obligation, or a burn monitor, needs the monitor it watches
        reqs, mons = _slot(tag, slot, _slot_params(rng, floors, key, strict=rng.random() < 0.3) if False else
                           (_slot_params(rng, floors, key, True) if rng.random() < 0.3 else floors[key]), "tenant_floor")
        pack["requirements"] += reqs
        pack["monitors"] += mons
        if first_primary is None and slot[0] in {"rate", "agg", "zero"}:
            first_primary = mons[0]["name"]
    if first_primary is not None and rng.random() < 0.4:
        pack["responses"] = [_response(tag, first_primary, rng.choice(["warning", "critical"]))]
    return pack


def _valid(make: Callable[[], dict], lint: Callable[[dict], list]) -> dict:
    """A generated document that lints clean (the generator is allowed to draw an unreachable monitor now and then)."""
    for _ in range(40):
        raw = make()
        if not [i for i in lint(safe_load(_dump(raw))) if i["severity"] == "error"]:
            return raw
    raise AssertionError("the generator cannot produce a valid document")


def _floors(rng: random.Random) -> dict:
    return {slot: _floor_params(rng) for slot in ALL_SLOTS}


def _dump(doc: Any) -> str:
    return LEX.sub(r"\1", yaml.safe_dump(doc, sort_keys=False))


def _write(path: Path, doc: Any) -> Path:
    path.write_text(_dump(doc), encoding="utf-8")
    return path


# --- overlays -----------------------------------------------------------------------------------------------------------

def _overlay_overrides(rng: random.Random, base: dict, asts: list[tuple]) -> dict:
    """What an overlay may do to a base module: restate, tighten, and (sometimes) drop or loosen."""
    over: dict[str, Any] = {}
    if asts:
        clauses = []
        for ast in asts:
            roll = rng.random()
            if roll < 0.08:
                continue  # dropped: must be refused
            if roll < 0.2 and ast[0] == "=>" and ast[1][0] == "=>":
                # (a => b) => c rewritten as a => (b => c): another formula, whatever the text looks like
                clauses.append({"expr": _render(("=>", ast[1][1], ("=>", ast[1][2], ast[2])), rng)})
                continue
            clauses.append(_clause(ast, rng))
        over["constraints"] = {"structural": clauses}
    if rng.random() < 0.5:
        reqs, mons = copy.deepcopy(base["requirements"]), copy.deepcopy(base["monitors"])
        for req in reqs:
            roll = rng.random()
            if req["kind"] == "rate_bound" and roll < 0.4:
                req["max_rate"] = min(req["max_rate"], rng.choice(RATES))
            elif req["kind"] == "rate_bound" and roll < 0.5:
                req["max_rate"] = 0.1  # may loosen: refused
            elif req["kind"] == "aggregate_bound" and roll < 0.4:
                d = "lte" if "lte" in req["bound"] else "gte"
                req["bound"][d] = req["bound"][d] - 1 if d == "lte" and isinstance(req["bound"][d], int) else req["bound"][d]
        for mon in mons:
            if "confidence" in mon["decision"] and rng.random() < 0.4:
                mon["decision"]["confidence"] = max(mon["decision"]["confidence"], rng.choice(CONFIDENCES))
        if rng.random() < 0.08 and reqs:
            drop = reqs.pop(rng.randrange(len(reqs)))  # dropped: must be refused
            mons = [m for m in mons if m["requirement"] != drop["name"]]
        over["requirements"], over["monitors"] = reqs, mons
    return over


# --- the judge: written from the RFC text ------------------------------------------------------------------------------

def num(value: Any) -> Fraction:
    """The exact value of a number in a loaded document."""
    assert not isinstance(value, bool), value
    if isinstance(value, int):
        return Fraction(value)
    raw = getattr(value, "_raw_lexeme", None)
    return Fraction(raw if raw is not None else repr(value))


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=lambda v: str(num(v)))


def _plain(value: Any) -> Any:
    """A loaded value with every number as its exact text, so equality is exact (a float is not its neighbour)."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return ["#", str(num(value))]
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    raise AssertionError(type(value))


def _req_identity(req: dict, mons: dict[str, dict], reqs: dict[str, dict]) -> tuple:
    """RFC 0003 section 9.4: kind, unit, among, violation (aggregate: op, metric, digest, direction; obligation: of)."""
    kind = req["kind"]
    if kind in {"rate_bound", "zero_tolerance"}:
        return (kind, req["unit"], _canon(req.get("among")), _canon(req["violation"]))
    if kind == "aggregate_bound":
        agg = req["aggregate"]
        return (kind, req["unit"], _canon(req.get("among")), agg["op"], agg["metric"], agg["source_digest"],
                "lte" if "lte" in req["bound"] else "gte")
    watched = mons[req["of"]]
    return (kind, req["unit"], _mon_key(watched, mons, reqs))


def _mon_key(mon: dict, mons: dict[str, dict], reqs: dict[str, dict]) -> tuple:
    """RFC 0003 section 9.4: the effective key of a monitor."""
    req = reqs[mon["requirement"]]
    if req["kind"] in {"recovery_time", "evidence_liveness"}:
        return ("obligation", _req_identity(req, mons, reqs))
    ev = mon.get("evidence", {})
    return ("primary", _req_identity(req, mons, reqs), ev.get("source"), str(ev.get("deployment_environment", "production")).strip().lower(),
            ev.get("attribution", "agent_key_exact_v1"), mon["decision"]["method"], _canon(mon["decision"].get("threshold_factor")))


def _index(doc: dict) -> tuple[dict, dict]:
    return {m["name"]: m for m in doc.get("monitors") or []}, {r["name"]: r for r in doc.get("requirements") or []}


def _bound_ok(req: dict, floor_req: dict) -> bool:
    kind = floor_req["kind"]
    if kind == "rate_bound":
        return num(req["max_rate"]) <= num(floor_req["max_rate"])
    if kind == "aggregate_bound":
        d = "lte" if "lte" in floor_req["bound"] else "gte"
        return num(req["bound"][d]) <= num(floor_req["bound"][d]) if d == "lte" else num(req["bound"][d]) >= num(floor_req["bound"][d])
    if kind == "recovery_time":
        return req["within_hours"] <= floor_req["within_hours"]
    if kind == "evidence_liveness":
        return req["max_stale_windows"] <= floor_req["max_stale_windows"]
    return True


def _monitor_ok(mon: dict, floor_mon: dict, *, equal_min_samples: bool) -> bool:
    d, fd = mon["decision"], floor_mon["decision"]
    if "confidence" in fd and not ("confidence" in d and num(d["confidence"]) >= num(fd["confidence"])):
        return False
    if "min_samples" in fd:
        if "min_samples" not in d:
            return False
        if equal_min_samples and d["min_samples"] != fd["min_samples"]:
            return False
        if not equal_min_samples and d["min_samples"] < fd["min_samples"]:
            return False
    if "max_unresolved_fraction" in fd:
        # on a monitor a floor matches the value is the floor's (RFC 0015 section 2.5), as min_samples is
        if "max_unresolved_fraction" not in d:
            return False
        if equal_min_samples and num(d["max_unresolved_fraction"]) != num(fd["max_unresolved_fraction"]):
            return False
        if not equal_min_samples and num(d["max_unresolved_fraction"]) > num(fd["max_unresolved_fraction"]):
            return False
    if "episode" in floor_mon:
        e, fe = mon.get("episode") or {}, floor_mon["episode"]
        if not (e.get("closure_windows", 0) >= fe["closure_windows"] and e.get("closure_max_age_hours", 10 ** 9) <= fe["closure_max_age_hours"]):
            return False
    return mon.get("window") == floor_mon.get("window")


def _notify_rank(rule: dict) -> int:
    return {"info": 0, "warning": 1, "critical": 2}[rule.get("severity", "critical")]


def _rule_ok(result: dict, rmons: dict, rreqs: dict, doc: dict, dmons: dict, dreqs: dict, resp: dict, rule: dict) -> bool:
    out = next((r for r in result.get("responses") or [] if r["name"] == resp["name"]), None)
    if out is None:
        return False
    got = next((r for r in out["rules"] if r["id"] == rule["id"]), None)
    if got is None or got["do"] != rule["do"] or _notify_rank(got) < _notify_rank(rule):
        return False
    want = _mon_key(dmons[rule["trigger"]["monitor"]], dmons, dreqs)
    return got["trigger"].get("event") == rule["trigger"].get("event") and got["trigger"]["monitor"] in rmons and _mon_key(rmons[got["trigger"]["monitor"]], rmons, rreqs) == want


def covers(result: dict, doc: dict, *, floor: bool) -> list[str]:
    """What of ``doc`` (a pack when ``floor``) the result does not hold, as a list of problems (empty when it holds)."""
    problems: list[str] = []
    rmons, rreqs = _index(result)
    dmons, dreqs = _index(doc)
    for mon in doc.get("monitors") or []:
        key = _mon_key(mon, dmons, dreqs)
        matches = [m for m in result.get("monitors") or [] if _mon_key(m, rmons, rreqs) == key]
        if not matches:
            problems.append(f"no monitor of key of {mon['name']}")
            continue
        req = dreqs[mon["requirement"]]
        holds = [
            m for m in matches
            if _bound_ok(rreqs[m["requirement"]], req) and _monitor_ok(m, mon, equal_min_samples=floor)
        ]
        if floor and len(holds) != len(matches):
            problems.append(f"a monitor of the key of {mon['name']} is weaker than the floor")
        if not floor and not holds:
            problems.append(f"no monitor of the key of {mon['name']} is as strict")
    for resp in doc.get("responses") or []:
        for rule in resp["rules"]:
            if not _rule_ok(result, rmons, rreqs, doc, dmons, dreqs, resp, rule):
                problems.append(f"rule {resp['name']}/{rule['id']} lost or weakened")
    if not floor:
        for obj in doc.get("objectives") or []:
            if not any(o == obj for o in result.get("objectives") or []):
                problems.append(f"objective {obj['name']} lost")
    return problems


# a tiny parser for the clauses the generator writes: a => b (right-associative), or, and, not, atoms and parentheses
_TOKEN = re.compile(r"=>|\(|\)|'[^']*'|[^\s()]+")


def parse_clause(text: str) -> tuple:
    tokens = _TOKEN.findall(text)
    pos = 0

    def peek() -> Optional[str]:
        return tokens[pos] if pos < len(tokens) else None

    def take() -> str:
        nonlocal pos
        pos += 1
        return tokens[pos - 1]

    def implication() -> tuple:
        left = disjunction()
        if peek() == "=>":
            take()
            return ("=>", left, implication())
        return left

    def disjunction() -> tuple:
        node = conjunction()
        while peek() == "or":
            take()
            node = ("or", node, conjunction())
        return node

    def conjunction() -> tuple:
        node = unary()
        while peek() == "and":
            take()
            node = ("and", node, unary())
        return node

    def unary() -> tuple:
        if peek() == "not":
            take()
            return ("not", unary())
        if peek() == "(":
            take()
            node = implication()
            assert take() == ")"
            return node
        ident, eq, value = take(), take(), take()
        assert eq == "=", text
        return ("eq", ident, value)

    node = implication()
    assert pos == len(tokens), text
    return node


def clause_ast(clause: dict) -> tuple:
    if "expr" in clause:
        return parse_clause(clause["expr"])
    return ("=>", parse_clause(clause["when"]), parse_clause(clause["then"]))


def constraint_asts(doc: dict) -> list[tuple]:
    return [clause_ast(c) for c in (doc.get("constraints") or {}).get("structural") or []]


def canonical(doc: dict) -> str:
    """The document with every requirement, monitor and response named by its identity (names only are dropped)."""
    mons, reqs = _index(doc)
    order = sorted(
        (str(_mon_key(m, mons, reqs)) + "|" + str(m.get("applies_to")), m["name"]) for m in doc.get("monitors") or [])
    mon_names = {name: f"M{i}" for i, (_, name) in enumerate(order)}
    req_order = sorted((str(_req_identity(r, mons, reqs)), r["name"]) for r in doc.get("requirements") or [])
    req_names = {name: f"R{i}" for i, (_, name) in enumerate(req_order)}
    out = copy.deepcopy(_plain({k: v for k, v in doc.items() if k not in {"tvl", "pack"}}))
    for r in out.get("requirements") or []:
        r["name"] = req_names[r["name"]]
        if "of" in r:
            r["of"] = mon_names[r["of"]]
    for m in out.get("monitors") or []:
        m["name"], m["requirement"] = mon_names[m["name"]], req_names[m["requirement"]]
    for resp in out.get("responses") or []:
        for rule in resp["rules"]:
            rule["trigger"]["monitor"] = mon_names[rule["trigger"]["monitor"]]
    # responses are named after their (renamed) rules, so that the name carries no order
    for i, resp in enumerate(sorted(out.get("responses") or [], key=lambda r: json.dumps(r["rules"], sort_keys=True))):
        resp["name"] = f"S{i}"
    for key in ("requirements", "monitors", "responses"):
        if key in out:
            out[key] = sorted(out[key], key=lambda e: json.dumps(e, sort_keys=True))
    return json.dumps(out, sort_keys=True)


def ordered_canonical(doc: dict) -> str:
    """The document with every name replaced by its position, the lists kept in the order they were written."""
    mon_names = {m["name"]: f"M{i}" for i, m in enumerate(doc.get("monitors") or [])}
    req_names = {r["name"]: f"R{i}" for i, r in enumerate(doc.get("requirements") or [])}
    out = copy.deepcopy(_plain({k: v for k, v in doc.items() if k not in {"tvl", "pack"}}))
    for r in out.get("requirements") or []:
        r["name"] = req_names[r["name"]]
        if "of" in r:
            r["of"] = mon_names.get(r["of"], r["of"])
    for m in out.get("monitors") or []:
        m["name"], m["requirement"] = mon_names[m["name"]], req_names.get(m["requirement"], m["requirement"])
    for i, resp in enumerate(out.get("responses") or []):
        resp["name"] = f"S{i}"
        for rule in resp["rules"]:
            if "monitor" in rule["trigger"]:
                rule["trigger"]["monitor"] = mon_names.get(rule["trigger"]["monitor"], rule["trigger"]["monitor"])
            for field in ("only_while", "unless"):
                for guard in rule.get(field) or []:
                    if "monitor" in guard:
                        guard["monitor"] = mon_names.get(guard["monitor"], guard["monitor"])
    return json.dumps(out, sort_keys=True)


# --- running the commands ---------------------------------------------------------------------------------------------

def run_compose(argv: list[str]) -> tuple[Optional[str], Optional[dict]]:
    """Run tvl-compose in-process: (None, written document) when accepted, else (error code, None)."""
    out_path = Path(argv[argv.index("-o") + 1])
    old = sys.argv
    sys.argv = ["tvl-compose", *argv, "--format", "json"]
    buf = io.StringIO()
    try:
        with redirect_stdout(buf), redirect_stderr(io.StringIO()):
            compose_cli.main()
        code = 0
    except SystemExit as exc:
        code = int(exc.code or 0)
    finally:
        sys.argv = old
    if code == 0:
        return None, safe_load(out_path.read_text(encoding="utf-8"))
    text = buf.getvalue().strip()
    try:
        error = str(json.loads(text).get("error"))
    except ValueError:
        return f"crash:{text[-120:]}", None
    # the narrowing check of an overlay reports its findings as text: they are one refusal
    return ("overlay_narrowing" if error.startswith("Overlay validation failed") else error), None


def run_compile(source: Path, packs: list[Path], tmp: Path, tag: str) -> tuple[Optional[str], Optional[str], Optional[dict]]:
    """(None, digest, contract) when the module compiles with the packs, else (code, None, None)."""
    docs = [safe_load(source.read_text())] + [safe_load(p.read_text()) for p in packs]
    tokens = token_map_template(docs)
    for index, entry in enumerate(tokens["tokens"]):
        entry["hosted"] = f"tok_{index:04d}"
    token_file = tmp / f"tokens_{tag}.json"
    token_file.write_text(json.dumps(tokens))
    pack_args = [a for p in packs for a in ("--pack", str(p))]
    out_dir = tmp / f"out_{tag}"
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        code, result = compile_cli.run_cli([str(source), *pack_args, "--token-map", str(token_file),
                                            "--out-dir", str(out_dir), "--format", "json"])
    if code != 0:
        return result["issues"][0]["code"], None, None
    return None, result["contract_digest"], json.loads((out_dir / "runtime-contract.json").read_text())


def _rule_count(contract: dict) -> int:
    return sum(len(resp["rules"]) for resp in contract["declarations"].get("responses") or [])


def _newest_version(docs: list[dict]) -> Optional[str]:
    versions = [str(d["tvl_version"]) for d in docs if d.get("tvl_version") is not None]
    return max(versions, key=lambda v: tuple(int(x) for x in v.split("."))) if versions else None


def _effective_blocks(req: dict) -> bool:
    return req.get("blocks_promotion", True) is not False


KNOWN_REFUSALS = {
    "requirement_weaker_than_floor", "floor_min_samples_mismatch", "runtime_overlay_weakens", "runtime_incompatible_replacement",
    "evaluation_schedule_mismatch", "meet_incompatible_sections", "runtime_name_collision", "runtime_duplicate_key",
    "closure_unreachable", "recovery_deadline_impossible", "tenant_floor_outside_pack", "schema_error", "runtime_invalid_profile",
    "pack_requirement_unmonitored", "unknown_tvl_version", "runtime_missing_ref", "response_rule_id_duplicate",
    "runtime_version_required", "overlay_narrowing", "runtime_met_unreachable_at_min_samples",
    "floor_max_unresolved_fraction_mismatch",
}

#: A refusal is a code of this closed set; a code outside it, or a crash, fails the case.
STATS: dict[str, int] = {}


def _count(name: str) -> None:
    STATS[name] = STATS.get(name, 0) + 1


class Case:
    """One generated case: files on disk and the command line that composes them."""

    def __init__(self, rng: random.Random, tmp: Path, index: int) -> None:
        self.rng, self.tmp, self.index = rng, tmp, index
        self.floors = _floors(rng)
        n_modules = rng.choice([1, 2])
        self.overlay = n_modules == 1 and rng.random() < 0.45
        n_packs = rng.choice([0, 1, 1, 2, 2, 3])
        if n_modules == 1 and not self.overlay and n_packs == 0:
            n_packs = rng.choice([1, 2])
        versions = ["1.5", "1.6", "1.9"]
        asts = [_random_ast(rng) for _ in range(rng.choice([0, 1, 2, 3]))]
        strict = rng.random() < 0.7
        self.modules = []
        for i in range(n_modules):
            doc_asts = asts if (i == 0 or rng.random() < 0.85) else [_random_ast(rng)]
            self.modules.append(_valid(lambda: _module_doc(rng, rng.choice(TAGS), self.floors, strict, doc_asts, rng.choice(versions)), lint_module))
        if n_modules == 2 and rng.random() < 0.85:
            # the same non-runtime sections, as a meet needs
            for key in ("tvars", "objectives", "promotion_policy", "environment", "evaluation_set", "constraints"):
                if key in self.modules[0]:
                    self.modules[1][key] = copy.deepcopy(self.modules[0][key])
                else:
                    self.modules[1].pop(key, None)
        if n_modules == 2 and rng.random() < 0.2:
            # a module that declares no version, and so no runtime section: the meet takes the other's version
            plain = self.modules[rng.choice([0, 1])]
            for key in ("requirements", "monitors", "responses", "tvl_version"):
                plain.pop(key, None)
        pool = ["p", "q", "r"] + (list(TAGS) if rng.random() < 0.5 else [])  # a pack tag a module uses shares its names
        tags = rng.sample(pool, n_packs)
        self.packs = [_valid(lambda t=t: _pack_doc(rng, t, self.floors, rng.choice(versions)), lint_pack) for t in tags]
        self.asts = asts
        self.paths: dict[str, Path] = {}
        self.module_paths = [_write(tmp / f"mod{i}.yml", m) for i, m in enumerate(self.modules)]
        self.pack_paths = [_write(tmp / f"pack{i}.yml", p) for i, p in enumerate(self.packs)]
        self.first_input = self.module_paths[0]
        if self.overlay:
            base_path = tmp / "base.tvl.yml"
            _write(base_path, self.modules[0])
            over = {"_tvl_overlay": {"extends": "base.tvl.yml"}, "overrides": _overlay_overrides(rng, self.modules[0], asts)}
            self.first_input = _write(tmp / "overlay.yml", over)

    def argv(self, out: Path, *, packs: Optional[list[Path]] = None, first: Optional[Path] = None, other: Optional[Path] = None) -> list[str]:
        argv = [str(first or self.first_input)]
        for p in self.pack_paths if packs is None else packs:
            argv += ["--pack", str(p)]
        if len(self.modules) == 2:
            argv += ["--meet", str(other or self.module_paths[1])]
        return [*argv, "-o", str(out)]


def _judge_meet(result: dict, inputs: list[dict]) -> None:
    """RFC 0015 section 2.5 for a meet of two modules: the newest version, and a requirement that blocks still blocks."""
    assert result.get("tvl_version") == _newest_version(inputs), ("version", result.get("tvl_version"), _newest_version(inputs))
    rmons, rreqs = _index(result)
    for doc in inputs:
        dmons, dreqs = _index(doc)
        for req in doc.get("requirements") or []:
            if not _effective_blocks(req):
                continue
            ident = _req_identity(req, dmons, dreqs)
            twins = [r for r in result.get("requirements") or [] if _req_identity(r, rmons, rreqs) == ident]
            assert twins and all(_effective_blocks(t) for t in twins), ("blocks_promotion lost", req["name"])


def check_case(case: Case) -> str:
    """Run one case through every judgement; returns "accepted" or the refusal code."""
    tmp = case.tmp
    out = tmp / "out.yml"
    code, result = run_compose(case.argv(out))
    if len(case.modules) == 2:
        # (d) the meet of the same operands the other way round gives the same answer, or the same error
        code6, result6 = run_compose(case.argv(tmp / "swapped.yml", first=case.module_paths[1], other=case.module_paths[0]))
        assert code6 == code, ("d: the meet gave different answers in the two orders", code, code6)
        if code is None:
            assert ordered_canonical(result6) == ordered_canonical(result), "d: meet order changed more than names"
    if code is not None:
        assert not code.startswith("crash:"), code
        assert code in KNOWN_REFUSALS, ("a refusal outside the closed set", code)
        return code
    assert result is not None
    inputs = [safe_load(p.read_text()) for p in case.module_paths]
    packs = [safe_load(p.read_text()) for p in case.pack_paths]
    if len(inputs) == 2:
        _judge_meet(result, inputs)
    # (a) every pack holds in the result
    for pack in packs:
        problems = covers(result, pack, floor=True)
        assert not problems, ("a", problems)
    # (c) every input is held, or replaced by something at least as strict
    for doc in inputs:
        problems = covers(result, doc, floor=False)
        assert not problems, ("c", problems)
        wanted = [repr(a) for a in constraint_asts(doc)]
        have = [repr(a) for a in constraint_asts(result)]
        assert all(w in have for w in wanted), ("c constraints", wanted, have)
    # (b) the written file composed again with the same packs is accepted and equal; it compiles with them
    again = tmp / "again.yml"
    if case.pack_paths:
        code2, result2 = run_compose([str(out), *[a for p in case.pack_paths for a in ("--pack", str(p))], "-o", str(again)])
        assert code2 is None, ("b recompose", code2)
        assert _plain(result2) == _plain(result), "b: composing the output again changed it"
        code3, digest, contract = run_compile(out, case.pack_paths, tmp, "again")
        assert code3 is None, ("b compile", code3)
        # (e) the module the command composed, compiled with the packs, gives the contract of the composed file
        nopack = tmp / "nopack.yml"
        code0, _ = run_compose(case.argv(nopack, packs=[]))
        if code0 is None:
            source = nopack
        elif len(case.modules) == 1 and not case.overlay:
            source = case.module_paths[0]
        else:
            source = None
            _count("equivalence skipped: the operation needs the packs")
        if source is not None:
            code4, digest4, _ = run_compile(source, case.pack_paths, tmp, "source")
            assert (code4, digest4) == (None, digest), ("e: compile of the module differs from compile of its composition", code4)
            _count("equivalence checked")
            if code0 is not None:
                _count("equivalence checked: a floor supplied what the module left out")
        # (f) a response the module wrote, watching a monitor of a floor, is in the contract
        result_reqs = {r["name"]: r for r in result.get("requirements") or []}
        floors = [m for m in result.get("monitors") or [] if m.get("applies_to") == "tenant_floor"
                  and m.get("phase") == "runtime" and (m.get("evidence") or {}).get("source") == "customer_side"
                  and result_reqs[m["requirement"]]["kind"] in {"rate_bound", "zero_tolerance"}
                  and "threshold_factor" not in m["decision"]]
        if floors:
            authored = copy.deepcopy(result)
            authored.setdefault("responses", []).append(
                {"name": "zz_authored", "rules": [{"id": "authored", "trigger": {"monitor": floors[0]["name"], "event": "episode_opened"},
                                                    "do": "notify", "severity": "warning"}]})
            authored_path = _write(tmp / "authored.yml", authored)
            code7, _, contract7 = run_compile(authored_path, case.pack_paths, tmp, "authored")
            assert code7 is None, ("f: the module with its own response does not compile", code7)
            assert _rule_count(contract7) == _rule_count(contract) + 1, "f: a response the module wrote is not in its contract"
            _count("module response on a floor monitor compiled")
    else:
        assert not [i for i in lint_module(result) if i["severity"] == "error"], "the written file does not lint"
    # (d) pack order changes names only
    if len(case.pack_paths) >= 2:
        flipped = list(reversed(case.pack_paths))
        code5, result5 = run_compose(case.argv(tmp / "flipped.yml", packs=flipped))
        if code5 is None:
            assert canonical(result5) == canonical(result), "d: pack order changed more than names"
    return "accepted"


def check_pack_meet(rng: random.Random, tmp: Path) -> str:
    """The meet of two packs on the command line: a pack that holds both, in one order whichever is first."""
    floors = _floors(rng)
    versions = ["1.5", "1.6", "1.9"]
    tags = rng.sample(["p", "q", "r"], 2) if rng.random() < 0.5 else ["p", "p"]
    packs = [_valid(lambda t=t: _pack_doc(rng, t, floors, rng.choice(versions)), lint_pack) for t in tags]
    paths = [_write(tmp / f"pack{i}.yml", p) for i, p in enumerate(packs)]
    code, result = run_compose([str(paths[0]), "--meet", str(paths[1]), "-o", str(tmp / "out.yml")])
    code2, result2 = run_compose([str(paths[1]), "--meet", str(paths[0]), "-o", str(tmp / "swapped.yml")])
    assert code == code2, ("pack meet: different answers in the two orders", code, code2)
    if code is not None:
        assert not code.startswith("crash:"), code
        assert code in KNOWN_REFUSALS, ("a refusal outside the closed set", code)
        return code
    assert "pack" in result and "tvl" not in result
    assert ordered_canonical(result) == ordered_canonical(result2), "pack meet order changed more than names"
    inputs = [safe_load(p.read_text()) for p in paths]
    for pack in inputs:
        problems = covers(result, pack, floor=False)
        assert not problems, ("pack meet holds both packs", problems)
    return "accepted"


def run_chunk(chunk: int, tmp_path: Path) -> tuple[int, int, dict[str, int]]:
    rng = random.Random(SEED + chunk)
    accepted = refused = 0
    reasons: dict[str, int] = {}
    for index in range(CASES_PER_CHUNK):
        case_dir = tmp_path / f"c{index}"
        case_dir.mkdir()
        try:
            if rng.random() < 0.08:
                _count("pack meet")
                outcome = check_pack_meet(rng, case_dir)
            else:
                outcome = check_case(Case(rng, case_dir, index))
        except AssertionError as exc:
            raise AssertionError(f"chunk {chunk} case {index}: {exc}") from exc
        if outcome == "accepted":
            accepted += 1
        else:
            refused += 1
            reasons[outcome] = reasons.get(outcome, 0) + 1
    return accepted, refused, reasons


@pytest.mark.parametrize("chunk", range(CHUNKS))
def test_random_compositions_hold_the_packs_lose_nothing_and_write_files_that_compose_again(chunk: int, tmp_path: Path) -> None:
    STATS.clear()
    accepted, refused, reasons = run_chunk(chunk, tmp_path)
    print(f"CHUNK {chunk}: accepted={accepted} refused={refused} reasons={json.dumps(reasons, sort_keys=True)} "
          f"stats={json.dumps(STATS, sort_keys=True)}")
    assert accepted + refused == CASES_PER_CHUNK
    assert accepted >= CASES_PER_CHUNK // 10, "almost every case was refused: the property says little"
    assert refused >= CASES_PER_CHUNK // 10, "almost every case was accepted: the refusals are not exercised"
