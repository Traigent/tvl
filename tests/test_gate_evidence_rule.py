"""RFC 0015, the rule behind every refusal: evidence that is removed or corrupted never promotes.

For each scenario (a module and two bundles that do promote) every field of both bundles and the
configuration is deleted, nulled, emptied, zeroed, set true, set to text, set to an empty string, to
whitespace, to its own text with a trailing newline, set NaN and set negative, and every mapping gets
one extra unknown key, one at a time, through the command line and through the library. A variant must not crash and must
not promote, unless the field and the change are on the allow-list below. Each allow-list entry
states why the gate may still promote. A new allow-list entry is a contract change. An entry names the runner, the bundle and the exact
changes it permits, and each permitted change is one that a variant of some scenario promotes with."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

from tests.gate_inputs import _first_value, evaluation_block
from tvl.configuration import config_digest
from tvl.promotion import epsilon_pareto_gate
from tvl_tools.tvl_ci_gate import cli

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "conformance/cases/promotion-gate/base"
DELETED = object()
SKIP = object()


def _newline(value):
    return value + "\n" if isinstance(value, str) else SKIP


# A change is a value, or a function of the current value (``SKIP`` when it does not apply to it).
CHANGES = {
    "deleted": DELETED, "null": None, "empty": {}, "zero": 0, "true": True, "text": "x",
    "nan": float("nan"), "negative": -1,
    "empty string": "", "whitespace": "  ", "newline": _newline,
}
EXTRA_KEY = "zz_unknown_key"
TEXT_LABELS = {"text", "empty string", "whitespace", "newline"}

# (scenario, bundle, path regex, changes or None for all, reason).  "library" is the call of
# epsilon_pareto_gate without the command line; "cli" the command line; "*" both.
ALLOWED = [
    ("*", "cli", "*", r"(bundle_id|config_id)", {"deleted"} | TEXT_LABELS,
     "identifiers of the bundle or configuration; no statistic reads them"),
    ("*", "*", "*", r"objective_values\.[^.]+\.mean", {"zero", "negative"},
     "another finite mean is still well-formed evidence; the gate judges the number it is given"),
    ("*", "*", "*", r"objective_values\.[^.]+\.std", {"zero"},
     "a standard deviation of 0 is well-formed evidence; the gate judges the number it is given"),
    ("*", "*", "*", r"objective_values\.[^.]+\.samples\.\d+", {"deleted"},
     "one sample of several is still well-formed evidence; the gate judges the samples it is given"),
    ("*", "*", "incumbent", r"objective_values\.[^.]+\.samples\.\d+", {"zero"},
     "a sample of 0 among several is a finite number; the gate judges the samples it is given"),
    ("paired-samples", "*", "candidate", r"objective_values\.accuracy\.paired", {"deleted"},
     "`paired` chooses the test; absent means Welch's test, which on these samples also promotes"),
    ("*", "*", "incumbent", r"chance_outcomes(\.[^.]+)?", {"deleted"},
     "a chance constraint certifies the candidate alone; an incumbent outcome that is absent is nothing to validate"),
    ("realized", "*", "*", r"monitor_outcomes\.R1_gate\.complete", {"deleted"},
     "R1 is a rate_bound requirement: `complete` does not enter its verdict (only a zero_tolerance requirement needs it)"),
    ("*", "library", "*", r"", {"extra key"},
     "the library reads three sections of a bundle; a key of the bundle itself is not evidence and cannot supply any (the command line refuses it)"),
    ("*", "*", "incumbent", r"monitor_outcomes", {"deleted", "empty"},
     "the duty to supply monitor evidence is the candidate's; nothing supplied is nothing to validate"),
    ("*", "*", "incumbent", r"chance_outcomes", {"empty"},
     "the duty to supply chance evidence is the candidate's; nothing supplied is nothing to validate"),
    ("*", "*", "incumbent", r"monitor_outcomes\.[^.]+", {"deleted"},
     "the duty to supply monitor evidence is the candidate's; a supplied incumbent outcome is still validated"),
    ("*", "*", "incumbent", r"monitor_outcomes\.[^.]+\.n", {"zero"},
     "0 is a well-formed count; the incumbent's monitor outcome is validated and never evaluated"),
    ("*", "*", "incumbent", r"monitor_outcomes\.[^.]+\.sum", TEXT_LABELS,
     "a sum that is not an exact decimal is the documented UNKNOWN(aggregate_precision_limit) for the candidate; never evaluated for the incumbent"),
]


def allowed(scenario, runner, bundle, path, label):
    for sc, rn, bd, pattern, labels, _reason in ALLOWED:
        if sc in ("*", scenario) and rn in ("*", runner) and bd in ("*", bundle) \
                and re.fullmatch(pattern, path) and (labels is None or label in labels):
            return True
    return False


def load(path):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def docs(module, incumbent, candidate):
    chosen = {t["name"]: _first_value(t) for t in module.get("tvars", [])}
    config = {"config_id": "t.config", "module_id": module["tvl"]["module"], "assignments": chosen}
    out = {"module": module, "config": config}
    for role, vals in (("incumbent", incumbent), ("candidate", candidate)):
        bundle = {"bundle_id": f"t.{role}", "config_id": "t.config", "module_id": module["tvl"]["module"]}
        bundle["evaluation"] = evaluation_block(module, config_digest(config) if role == "candidate" else None)
        bundle.update(copy.deepcopy(vals))
        out[role] = bundle
    return out


def base_module():
    module = load(BASE / "module.tvl.yml")
    module["tvl_version"] = "1.8"
    return module


def scenarios():
    stat = lambda mean: {"mean": mean, "std": 0.05, "n": 500}  # noqa: E731
    out = {}
    out["maximize"] = docs(base_module(), {"objective_values": {"accuracy": stat(0.80)}},
                           {"objective_values": {"accuracy": stat(0.90)}})
    minimize = base_module()
    minimize["objectives"] = [{"name": "latency", "direction": "minimize"}]
    minimize["promotion_policy"]["min_effect"] = {"latency": 0.01}
    out["minimize"] = docs(minimize, {"objective_values": {"latency": stat(1.0)}},
                           {"objective_values": {"latency": stat(0.8)}})
    out["paired-samples"] = docs(
        base_module(),
        {"objective_values": {"accuracy": {"samples": [0.80, 0.81, 0.79, 0.80, 0.82, 0.80]}}},
        {"objective_values": {"accuracy": {"samples": [0.90, 0.92, 0.89, 0.91, 0.92, 0.90], "paired": True}}})
    rich = base_module()
    rich["objectives"].append({"name": "len", "band": {"target": [90, 110], "test": "TOST", "alpha": 0.05}})
    rich["promotion_policy"]["chance_constraints"] = [{"name": "harm", "threshold": 0.05, "confidence": 0.95}]
    side = {"len": {"mean": 100, "std": 2, "n": 200}}
    out["band+chance"] = docs(
        rich,
        {"objective_values": {"accuracy": stat(0.80), **side}, "chance_outcomes": {"harm": {"violations": 0, "trials": 500}}},
        {"objective_values": {"accuracy": stat(0.90), **side}, "chance_outcomes": {"harm": {"violations": 0, "trials": 500}}})
    quality = {"samples": [0.9, 0.91, 0.89, 0.9, 0.92, 0.9, 0.89, 0.91, 0.9, 0.9]}
    old = {"samples": [0.8, 0.81, 0.79, 0.8, 0.82, 0.8, 0.79, 0.81, 0.8, 0.8]}
    gate_set = load(ROOT / "spec/examples/runtime-1.3/14-release-gate-on-eval-set.tvl.yml")
    gate_counts = {"grounded_answers_gate": {"n": 500, "k": 0, "u": 0, "pl": 0},
                   "no_crm_delete_gate": {"n": 500, "k": 0, "u": 0, "pl": 0, "complete": True}}
    counts = {"R1_gate": {"n": 29, "k": 0, "u": 0, "pl": 0, "complete": True},
              "R4_gate": {"n": 12, "k": 0, "u": 0, "pl": 0, "complete": True},
              "R6_gate": {"n": 40, "sum": "1.9", "complete": True}}
    out["monitors"] = docs(gate_set, {"objective_values": {"quality": old}, "monitor_outcomes": copy.deepcopy(gate_counts)},
                           {"objective_values": {"quality": quality}, "monitor_outcomes": copy.deepcopy(gate_counts)})
    full = load(ROOT / "spec/examples/realizations-1.8/02-release-requirements-realized.tvl.yml")
    out["realized"] = docs(full, {"objective_values": {"quality": old}, "monitor_outcomes": copy.deepcopy(counts)},
                           {"objective_values": {"quality": quality}, "monitor_outcomes": copy.deepcopy(counts)})
    return out


SCENARIOS = scenarios()


def run_cli(tmp_path, d):
    paths = []
    for key in ("module", "incumbent", "candidate", "config"):
        path = tmp_path / f"{key}.yml"
        path.write_text(d[key] if isinstance(d[key], str) else yaml.safe_dump(d[key], sort_keys=False), encoding="utf-8")
        paths.append(str(path))
    argv = sys.argv
    sys.argv = ["tvl-ci-gate", paths[0], paths[1], paths[2], "--config", paths[3], "--json"]
    out, code = io.StringIO(), 0
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                cli.main()
            except SystemExit as exc:
                code = exc.code or 0
    except Exception as exc:  # a crash is a failure of the gate, reported as such
        return f"CRASH {type(exc).__name__}", 1
    finally:
        sys.argv = argv
    try:
        return json.loads(out.getvalue()).get("decision"), code
    except ValueError:
        return "NOJSON", code


def paths_of(value, prefix=()):
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) and len(value) < 12 else ()
    for key, child in items:
        yield prefix + (key,)
        yield from paths_of(child, prefix + (key,))


def changed(doc, path, change):
    """The document with the value at ``path`` changed, or ``SKIP`` when the change does not apply to it."""
    doc = copy.deepcopy(doc)
    node = doc
    for key in path[:-1]:
        node = node[key]
    if change is DELETED:
        del node[path[-1]]
    else:
        new = change(node[path[-1]]) if callable(change) else change
        if new is SKIP:
            return SKIP
        node[path[-1]] = new
    return doc


def with_extra_key(doc, path):
    """The document with one unknown key added to the mapping at ``path`` (the root when ``path`` is empty)."""
    doc = copy.deepcopy(doc)
    node = doc
    for key in path:
        node = node[key]
    node[EXTRA_KEY] = 1
    return doc


def variants(doc):
    """Every ``(dotted path, label, variant)`` of ``doc``: each value changed as ``CHANGES`` says, and each mapping given
    an extra key."""
    for path in paths_of(doc):
        for label, change in CHANGES.items():
            variant = changed(doc, path, change)
            if variant is not SKIP:
                yield ".".join(map(str, path)), label, variant
    for path in [(), *(p for p in paths_of(doc) if isinstance(_at(doc, p), dict))]:
        yield ".".join(map(str, path)), "extra key", with_extra_key(doc, path)


def _at(doc, path):
    for key in path:
        doc = doc[key]
    return doc


def same(a, b):
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_every_scenario_promotes_before_anything_is_removed(name, tmp_path):
    assert run_cli(tmp_path, SCENARIOS[name]) == ("Promote", 0)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_removed_or_corrupted_evidence_never_promotes_through_the_command_line(name, tmp_path):
    base, bad = SCENARIOS[name], []
    for bundle in ("incumbent", "candidate", "config"):
        for dotted, label, variant in variants(base[bundle]):
            if same(variant, base[bundle]):
                continue
            result = run_cli(tmp_path, {**base, bundle: variant})
            crash = str(result[0]).startswith("CRASH") or result[0] == "NOJSON"
            promoted = result[0] == "Promote" or result[1] == 0
            if crash or (promoted and not allowed(name, "cli", bundle, dotted, label)):
                bad.append((bundle, dotted, label, result))
    assert not bad, bad


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_removed_or_corrupted_evidence_never_promotes_through_the_library(name):
    base, bad = SCENARIOS[name], []
    module = base["module"]
    for bundle in ("incumbent", "candidate"):
        evidence = {k: v for k, v in base[bundle].items() if k in ("objective_values", "chance_outcomes", "monitor_outcomes")}
        for dotted, label, variant in variants(evidence):
            if same(variant, evidence):
                continue
            pair = {"incumbent": base["incumbent"], "candidate": base["candidate"]}
            pair[bundle] = {**base[bundle], **{k: v for k, v in variant.items()}}
            for gone in set(evidence) - set(variant):
                del pair[bundle][gone]
            try:
                result = epsilon_pareto_gate(
                    pair["incumbent"], pair["candidate"], dict(module["promotion_policy"]), module["objectives"],
                    requirements=module.get("requirements"), monitors=module.get("monitors"))[0]
            except Exception as exc:
                # a refusal is a SchemaError or a closed runtime error; anything else is a crash
                result = "refused" if type(exc).__name__ in ("SchemaError", "RuntimeClosedError") else f"CRASH {type(exc).__name__}"
            if str(result).startswith("CRASH") or (result == "Promote" and not allowed(name, "library", bundle, dotted, label)):
                bad.append((bundle, dotted, label, result))
    assert not bad, bad


def test_the_allow_list_gives_a_reason_for_every_entry():
    assert all(len(entry) == 6 and entry[5].strip() for entry in ALLOWED)


def test_a_float_setting_and_a_longer_decimal_are_not_the_same_setting(tmp_path):
    """0.1 and 0.100000000000000001 write one JSON number and so one digest: evidence for either would promote the other."""
    module = base_module()
    module["tvars"].append({"name": "x", "type": "float", "domain": {"range": [0.1, 0.100000000000000001], "resolution": 1.0e-18}})
    base = docs(module, {"objective_values": {"accuracy": {"mean": 0.80, "std": 0.05, "n": 500}}},
                {"objective_values": {"accuracy": {"mean": 0.90, "std": 0.05, "n": 500}}})
    assert base["config"]["assignments"]["x"] == 0.1
    assert run_cli(tmp_path, base) == ("Promote", 0)
    text = yaml.safe_dump(base["config"], sort_keys=False).replace("x: 0.1", "x: 0.100000000000000001")
    assert "0.100000000000000001" in text
    result = run_cli(tmp_path, {**base, "config": text})
    assert result[0] != "Promote" and result[1] == 2
