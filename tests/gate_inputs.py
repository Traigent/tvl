"""Valid gate inputs for a module: a candidate configuration, and bundles that name what the module pins.

Tests that exercise a later step of tvl-ci-gate (readiness, statistics) must first get past the
candidate's validity and the evidence identity; this builds inputs that do, for any module whose
tvars have enumerated, set or range domains."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
import yaml

from tvl.configuration import config_digest


def _first_value(tvar: dict[str, Any]) -> Any:
    domain = tvar["domain"]
    if isinstance(domain, list):
        return domain[0]
    if "set" in domain:
        return domain["set"][0]
    return domain["range"][0]


def evaluation_block(module: dict[str, Any], digest: str | None = None) -> dict[str, Any]:
    pinned = (module.get("evaluation_set") or {}).get("holdout") or module["evaluation_set"]
    block: dict[str, Any] = {"dataset": pinned["dataset"]}
    for key in ("seed", "digest"):
        if key in pinned:
            block[key] = pinned[key]
    block["snapshot_id"] = module["environment"]["snapshot_id"]
    if digest is not None:
        block["config_digest"] = digest
    return block


def write_inputs(
    module: dict[str, Any],
    tmp_path: Path,
    incumbent: dict[str, Any],
    candidate: dict[str, Any],
    assignments: dict[str, Any] | None = None,
) -> tuple[Path, Path, Path]:
    """Write a configuration and two bundles (evidence as given, identity filled in); return their paths."""
    chosen = {t["name"]: _first_value(t) for t in module.get("tvars", [])}
    chosen.update(assignments or {})
    config = {"config_id": "test.candidate", "module_id": module["tvl"]["module"], "assignments": chosen}
    digest = config_digest(config)
    paths = []
    for name, doc in (("config", config), ("incumbent", incumbent), ("candidate", candidate)):
        doc = dict(doc)
        if name != "config":
            doc.setdefault("bundle_id", f"test.{name}")
            doc.setdefault("config_id", f"test.{name}")
            doc.setdefault("module_id", module["tvl"]["module"])
            doc["evaluation"] = evaluation_block(module, digest if name == "candidate" else None)
        path = tmp_path / f"{name}.yml"
        path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
        paths.append(path)
    return paths[0], paths[1], paths[2]


@contextmanager
def schema_error() -> Iterator[Any]:
    """Expect a SchemaError, matched by name: some tests load the package under other module names."""
    with pytest.raises(Exception) as info:
        yield info
    assert type(info.value).__name__ == "SchemaError", repr(info.value)
