"""RFC 0015 sections 2.5 and 2.8, end to end through real command lines and files.

A floor is enforced against the packs given to each command; a module file carries no floor record. The expectations
come from the RFC, not from the tools' output:

* an untouched file always goes through every step, and the contract compiled from it with the packs is the contract
  compiled from the source with the packs (RFC 0015 section 2.8: both tools give one answer);
* a file whose floor-matched ``min_samples`` is raised is refused at the next step that has the packs (section 2.5:
  the value must equal the floor's);
* every other tampering is refused, or leaves the floor intact: what comes out satisfies the floor (equal
  ``min_samples``, a limit no looser than the floor's) and, for floor-only monitors, compiles to the source's contract.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Callable, Optional

import pytest
import yaml

import tvl_tools.tvl_compile_runtime.cli as compile_cli
import tvl_tools.tvl_compose.cli as compose_cli
from tvl.lints import _monitor_effective_key
from tvl.runtime_projection import token_map_template

from tests.test_rfc0015_composition import _module, _pack

FLOOR_CODES = {"floor_min_samples_mismatch", "requirement_weaker_than_floor"}


def _other_key_pack(label: str, max_rate: float) -> dict:
    """A floor on another environment (another monitor key) than ``_module`` and ``_pack`` use."""
    pack = _pack(label, max_rate=max_rate)
    pack["monitors"][0]["evidence"]["deployment_environment"] = "staging"
    return pack


# kind of module -> name of pack set -> the packs given to every command
CASES: dict[str, dict[str, Callable[[], tuple[dict, list[dict]]]]] = {
    "matched": {
        "one": lambda: (_module(max_rate=0.05), [_pack("a", max_rate=0.05)]),
        "two": lambda: (_module(max_rate=0.05), [_pack("a", max_rate=0.05), _pack("b", max_rate=0.1)]),
        "twice": lambda: (_module(max_rate=0.05), [_pack("a", max_rate=0.05)] * 2),
    },
    "unmatched": {
        "one": lambda: (_module(), [_other_key_pack("u", 0.05)]),
        "two": lambda: (_module(), [_other_key_pack("u", 0.05), _other_key_pack("v", 0.1)]),
        "twice": lambda: (_module(), [_other_key_pack("u", 0.05)] * 2),
    },
    "both": {
        "one": lambda: (_module(max_rate=0.05), [_other_key_pack("u", 0.05)]),
        "two": lambda: (_module(max_rate=0.05), [_pack("a", max_rate=0.05), _other_key_pack("u", 0.05)]),
        "twice": lambda: (_module(max_rate=0.05), [_other_key_pack("u", 0.05)] * 2),
    },
}
PIPELINES = ["compose", "compose_compile", "compose_overlay_compile", "compose_meet_compile", "compose_compose"]


def _tamper_untouched(doc: dict) -> None:
    pass


def _first_floor_or_any(doc: dict) -> int:
    for index, mon in enumerate(doc["monitors"]):
        if mon.get("applies_to") == "tenant_floor":
            return index
    return 0


def _tamper_raise(doc: dict) -> None:
    for mon in doc["monitors"]:
        mon["decision"]["min_samples"] = 5000


def _tamper_loosen(doc: dict) -> None:
    for req in doc["requirements"]:
        req["max_rate"] = min(0.9, req["max_rate"] * 4)


def _tamper_delete(doc: dict) -> None:
    del doc["monitors"][_first_floor_or_any(doc)]


def _tamper_rename(doc: dict) -> None:
    doc["monitors"][_first_floor_or_any(doc)]["name"] = "renamed_m"


def _tamper_scope(doc: dict) -> None:
    doc["monitors"][_first_floor_or_any(doc)]["evidence"]["deployment_environment"] = "staging"


TAMPERINGS: dict[str, Callable[[dict], None]] = {
    "untouched": _tamper_untouched,
    "raised": _tamper_raise,
    "loosened": _tamper_loosen,
    "deleted": _tamper_delete,
    "renamed": _tamper_rename,
    "scope": _tamper_scope,
}


class _Cli:
    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
        self.tmp, self.monkeypatch, self.capsys = tmp, monkeypatch, capsys
        self.count = 0

    def compose(self, argv: list[str]) -> tuple[bool, Optional[str]]:
        self.monkeypatch.setattr(sys, "argv", ["tvl-compose", *argv, "--format", "json"])
        try:
            compose_cli.main()
            code = 0
        except SystemExit as exc:
            code = int(exc.code or 0)
        out = self.capsys.readouterr().out
        if code == 0:
            return True, None
        try:
            return False, json.loads(out).get("error")
        except ValueError:
            return False, out[:200]

    def compile(self, source: Path, packs: list[Path], tokens: Path) -> tuple[bool, Optional[str]]:
        self.count += 1
        pack_args = [arg for p in packs for arg in ("--pack", str(p))]
        code, result = compile_cli.run_cli([
            str(source), *pack_args, "--token-map", str(tokens), "--out-dir", str(self.tmp / f"out{self.count}"),
            "--format", "json"])
        self.capsys.readouterr()
        return (True, result["contract_digest"]) if code == 0 else (False, result["issues"][0]["code"])


def _write(path: Path, doc: dict) -> Path:
    path.write_text(yaml.safe_dump(doc))
    return path


def _floor_holds(document: dict, packs: list[dict]) -> bool:
    """Every monitor that a pack floor matches has the floor's min_samples and a limit no looser than the floor's."""
    for pack in packs:
        floor_reqs = {r["name"]: r for r in pack["requirements"]}
        for fmon in pack["monitors"]:
            freq = floor_reqs[fmon["requirement"]]
            reqs = {r["name"]: r for r in document.get("requirements") or []}
            for mon in document.get("monitors") or []:
                req = reqs.get(mon["requirement"])
                if req is None or mon.get("applies_to") == "tenant_floor" and mon["name"] != fmon["name"]:
                    continue
                if _monitor_effective_key(mon, req) != _monitor_effective_key(fmon, freq):
                    continue
                if mon["decision"].get("min_samples", 200) != fmon["decision"]["min_samples"]:
                    return False
                if req["max_rate"] > freq["max_rate"]:
                    return False
    return True


@pytest.mark.parametrize("tampering", list(TAMPERINGS))
@pytest.mark.parametrize("pipeline", PIPELINES)
@pytest.mark.parametrize("pack_set", ["one", "two", "twice"])
@pytest.mark.parametrize("kind", list(CASES))
def test_floors_hold_across_files_and_commands(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
        kind: str, pack_set: str, pipeline: str, tampering: str) -> None:
    module, packs = CASES[kind][pack_set]()
    cli = _Cli(tmp_path, monkeypatch, capsys)
    module_path = _write(tmp_path / "module.yml", module)
    pack_paths = [_write(tmp_path / f"pack{i}.yml", p) for i, p in enumerate(packs)]
    pack_args = [arg for p in pack_paths for arg in ("--pack", str(p))]
    tokens = token_map_template([module, *packs])
    for index, entry in enumerate(tokens["tokens"]):
        entry["hosted"] = f"tok_{index:04d}"
    tokens_path = tmp_path / "tokens.json"
    tokens_path.write_text(json.dumps(tokens))

    # the source compiled with the packs directly: what every untouched route must reproduce
    ok, reference = cli.compile(module_path, pack_paths, tokens_path)
    assert ok, reference

    first = tmp_path / "first.yml"
    assert cli.compose([str(module_path), *pack_args, "-o", str(first)]) == (True, None)
    document = yaml.safe_load(first.read_text())
    TAMPERINGS[tampering](document)
    current = _write(tmp_path / "current.yml", document)
    steps: list[tuple[bool, Optional[str]]] = []
    produced: list[Path] = []

    if pipeline == "compose":
        out = tmp_path / "s1.yml"
        steps.append(cli.compose([str(current), *pack_args, "-o", str(out)]))
        produced.append(out)
    elif pipeline == "compose_compile":
        steps.append(cli.compile(current, pack_paths, tokens_path))
    elif pipeline == "compose_overlay_compile":
        overlay = _write(tmp_path / "overlay.yml", {"_tvl_overlay": {"extends": "current.yml"}, "overrides": {}})
        out = tmp_path / "s1.yml"
        steps.append(cli.compose([str(overlay), *pack_args, "-o", str(out)]))
        produced.append(out)
        if steps[-1][0]:
            steps.append(cli.compile(out, pack_paths, tokens_path))
    elif pipeline == "compose_meet_compile":
        clean = _write(tmp_path / "clean.yml", yaml.safe_load(first.read_text()))
        out = tmp_path / "s1.yml"
        steps.append(cli.compose([str(current), "--meet", str(clean), *pack_args, "-o", str(out)]))
        produced.append(out)
        if steps[-1][0]:
            steps.append(cli.compile(out, pack_paths, tokens_path))
    else:
        out = tmp_path / "s1.yml"
        steps.append(cli.compose([str(current), *pack_args, "-o", str(out)]))
        produced.append(out)
        if steps[-1][0]:
            again = tmp_path / "s2.yml"
            steps.append(cli.compose([str(out), *pack_args, "-o", str(again)]))
            produced.append(again)
    if pipeline == "compose_compile":
        pass
    elif pipeline == "compose":
        pass
    if pipeline in {"compose", "compose_compose"} and steps[-1][0]:
        steps.append(cli.compile(produced[-1], pack_paths, tokens_path))

    refused = [step for step in steps if not step[0]]
    if tampering == "untouched":
        assert not refused, steps
        assert steps[-1] == (True, reference), steps
        if pipeline == "compose_compose":
            assert yaml.safe_load(produced[0].read_text()) == yaml.safe_load(produced[1].read_text()) == document
        return
    if tampering == "raised":
        assert refused and refused[0][1] in FLOOR_CODES, steps
        return
    if refused:
        return  # refused at the latest by the last step that has the packs
    # accepted: the floor is intact in everything that came out
    for path in produced:
        assert _floor_holds(yaml.safe_load(path.read_text()), packs), (tampering, path.name)
    final_compile = steps[-1]
    if final_compile[0] and kind == "unmatched":
        # a floor-only monitor is the pack's own contract: nothing in the file can change the compiled contract
        assert final_compile == (True, reference), steps


@pytest.mark.parametrize("kind", ["matched", "unmatched", "both"])
def test_a_composed_file_met_with_its_own_pack_succeeds_and_a_raised_copy_is_refused(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, kind: str) -> None:
    module, packs = CASES[kind]["one"]()
    cli = _Cli(tmp_path, monkeypatch, capsys)
    module_path = _write(tmp_path / "module.yml", module)
    pack_path = _write(tmp_path / "pack.yml", packs[0])
    first = tmp_path / "first.yml"
    assert cli.compose([str(module_path), "--pack", str(pack_path), "-o", str(first)]) == (True, None)
    assert cli.compose([str(first), "--meet", str(pack_path), "-o", str(tmp_path / "met.yml")]) == (True, None)
    document = yaml.safe_load(first.read_text())
    _tamper_raise(document)
    raised = _write(tmp_path / "raised.yml", document)
    ok, code = cli.compose([str(raised), "--meet", str(pack_path), "-o", str(tmp_path / "bad.yml")])
    assert not ok and code in FLOOR_CODES
