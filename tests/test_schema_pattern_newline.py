"""A pattern-checked string never accepts a trailing newline (RFC 0015 2.3).

In Python, ``$`` matches before a final newline, so an anchored pattern such as ``^[0-9a-f]{64}$`` accepts
a digest followed by ``\\n``. Every pattern in the schemas ends with ``(?!\\n)$``, which is the same rule in
Python and in ECMAScript, and every Python check of contract text ends with ``\\Z``."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any, Iterator

import pytest
import yaml

from tvl.schema import measurement_validator, pack_validator, validator, configuration_validator

ROOT = Path(__file__).resolve().parents[1]
GRAMMAR = ROOT / "spec/grammar"
# The schemas of earlier runtime formats are frozen byte for byte (tests/test_runtime_rfc0005.py); their patterns are
# not part of the gate and keep their bytes.
FROZEN = {"tvl-runtime-contract.schema.json", "tvl-runtime-local.schema.json", "tvl-runtime-contract-v2.schema.json",
          "tvl-runtime-local-v2.schema.json", "tvl-runtime-report.schema.json"}
SCHEMAS = sorted(path for path in GRAMMAR.glob("*.schema.json") if path.name not in FROZEN)
GUARD = "(?!\n)$"


def patterns(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "pattern" and isinstance(value, str):
                yield value
            else:
                yield from patterns(value)
    elif isinstance(node, list):
        for value in node:
            yield from patterns(value)


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: p.name)
def test_every_schema_pattern_that_ends_at_the_end_of_the_text_refuses_a_final_newline(path):
    schema = json.loads(path.read_text(encoding="utf-8"))
    for pattern in patterns(schema):
        if pattern.endswith("$"):
            assert pattern.endswith(GUARD), f"{path.name}: {pattern!r} accepts a trailing newline"
            assert re.search(pattern, "x") is None or True  # the pattern compiles
        assert not pattern.endswith("\\n$"), pattern


@pytest.mark.parametrize("path", SCHEMAS, ids=lambda p: p.name)
def test_no_schema_pattern_is_unanchored_at_the_start_without_a_reason(path):
    schema = json.loads(path.read_text(encoding="utf-8"))
    for pattern in patterns(schema):
        assert pattern.startswith("^"), f"{path.name}: {pattern!r}"


def all_errors(error: Any) -> Iterator[Any]:
    yield error
    for child in error.context or ():
        yield from all_errors(child)


def pattern_hits(schema_validator: Any, doc: Any) -> set[tuple[tuple, str]]:
    hits = set()
    for top in schema_validator.iter_errors(doc):
        for error in all_errors(top):
            if error.validator == "pattern" and isinstance(error.instance, str):
                hits.add((tuple(error.absolute_path), error.instance))
    return hits


def value_paths(doc: Any, path: tuple = ()) -> Iterator[tuple]:
    if isinstance(doc, dict):
        for key, value in doc.items():
            yield from value_paths(value, path + (key,))
    elif isinstance(doc, list):
        for index, value in enumerate(doc):
            yield from value_paths(value, path + (index,))
    elif isinstance(doc, str):
        yield path


def with_suffix(doc: Any, suffix: str, paths: set[tuple]) -> Any:
    """``doc`` with ``suffix`` appended to the string values at ``paths``."""
    def walk(node: Any, path: tuple) -> Any:
        if isinstance(node, dict):
            return {key: walk(value, path + (key,)) for key, value in node.items()}
        if isinstance(node, list):
            return [walk(value, path + (i,)) for i, value in enumerate(node)]
        if isinstance(node, str) and path in paths:
            return node + suffix
        return node

    return walk(doc, ())


def refused_values(schema_validator: Any, doc: Any, label: str) -> int:
    """Append a character no pattern accepts to every string value; each one a pattern then refuses must also
    refuse a trailing newline. Returns how many values are pattern-checked."""
    paths = set(value_paths(doc))
    checked = pattern_hits(schema_validator, with_suffix(doc, "\x01", paths))
    newline = pattern_hits(schema_validator, with_suffix(doc, "\n", paths))
    missing = {(path, text[:-1] + "\n") for path, text in checked} - newline
    assert not missing, f"{label}: a trailing newline is accepted at {sorted(missing, key=str)[:5]}"
    return len(checked)


def refused_keys(schema_validator: Any, doc: dict, parent: tuple, label: str) -> int:
    """The same for the names of the mapping at ``parent`` (``propertyNames`` patterns)."""
    node = doc
    for part in parent:
        node = node[part]
    count = 0
    for key in list(node):
        probe = copy.deepcopy(doc)
        target = probe
        for part in parent:
            target = target[part]
        target[key + "\x01"] = target.pop(key)
        if not any(path == parent and text == key + "\x01" for path, text in pattern_hits(schema_validator, probe)):
            continue
        probe = copy.deepcopy(doc)
        target = probe
        for part in parent:
            target = target[part]
        target[key + "\n"] = target.pop(key)
        assert any(path == parent and text == key + "\n" for path, text in pattern_hits(schema_validator, probe)), (
            f"{label}: the name {key!r} accepts a trailing newline"
        )
        count += 1
    return count


def valid_modules() -> list[Path]:
    paths = sorted((ROOT / "spec/examples").rglob("*.tvl.yml")) + [ROOT / "conformance/cases/promotion-gate/base/module.tvl.yml"]
    chosen = []
    for path in paths:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and not list(validator().iter_errors(doc)):
            chosen.append(path)
    return chosen[:: max(1, len(chosen) // 12)]


@pytest.mark.parametrize("path", valid_modules(), ids=lambda p: p.name)
def test_a_module_refuses_a_trailing_newline_in_every_pattern_checked_string(path):
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    refused_values(validator(), doc, f"module {path.name}")


def test_the_modules_exercise_many_pattern_checked_strings():
    total = sum(
        refused_values(validator(), yaml.safe_load(path.read_text(encoding="utf-8")), path.name)
        for path in valid_modules()
    )
    assert total >= 20, total


def test_a_pack_refuses_a_trailing_newline_in_every_pattern_checked_string():
    path = ROOT / "spec/examples/book/ch12/company-floors.pack.yml"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert not list(pack_validator().iter_errors(doc))
    assert refused_values(pack_validator(), doc, "pack") >= 1


def test_a_bundle_refuses_a_trailing_newline_in_every_pattern_checked_string():
    doc = yaml.safe_load((ROOT / "conformance/cases/promotion-gate/base/candidate.bundle.yml").read_text(encoding="utf-8"))
    doc["monitor_outcomes"] = {"R1_gate": {"n": 29, "k": 0, "u": 0, "pl": 0, "complete": True}}
    assert not list(measurement_validator().iter_errors(doc))
    assert refused_values(measurement_validator(), doc, "bundle") >= 1  # the digest
    assert refused_keys(measurement_validator(), doc, ("monitor_outcomes",), "bundle") == 1  # the monitor name


def test_a_configuration_refuses_a_trailing_newline_in_every_pattern_checked_string():
    doc = yaml.safe_load((ROOT / "conformance/cases/promotion-gate/base/candidate.config.yml").read_text(encoding="utf-8"))
    assert not list(configuration_validator().iter_errors(doc))
    assert refused_values(configuration_validator(), copy.deepcopy(doc), "configuration") == 0  # no pattern-checked text


PYTHON_CHECKS = [
    ("tvl.canonical", "REF_RE", "a" * 8),
    ("tvl.canonical", "HOSTED_CHECKER_RE", "customer:" + "a" * 64),
    ("tvl.canonical", "DECIMAL_STR_RE", "1.5"),
    ("tvl.structural_parser", "_IDENT_RE", "a.b"),
    ("tvl.realizations", "_RUNTIME_IDENT_RE", "ab"),
    ("tvl.realizations", "_CODE_IDENT_RE", "a.b"),
    ("tvl.realizations", "_DATASET_RE", "set-1"),
    ("tvl.lints", "_NORMATIVE_IDENT_RE", "a.b"),
    ("tvl.lints", "_CVAR_TYPE_RE", "bool"),
    ("tvl.lints", "_ENUM_ELEMENT_TYPE_RE", "enum[str]"),
    ("tvl.lints", "_RUNTIME_IDENT_RE", "ab"),
    ("tvl.lints", "_CODE_IDENT_RE", "a.b"),
    ("tvl.lints", "_FINGERPRINT_RE", "a" * 64),
    ("tvl.lints", "_CUSTOMER_CHECKER_RE", "customer:abc"),
    ("tvl.lints", "_UTC_INSTANT_RE", "2026-12-01T00:00:00Z"),
]


@pytest.mark.parametrize("module,name,valid", PYTHON_CHECKS)
def test_python_checks_of_contract_text_refuse_a_trailing_newline(module, name, valid):
    import importlib

    pattern = getattr(importlib.import_module(module), name)
    assert pattern.match(valid) is not None
    assert pattern.match(valid + "\n") is None
