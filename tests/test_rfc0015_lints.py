"""RFC 0015 §2.9 and the language-reference checks: version 1.9, snapshot ids, tuned-variable scopes, epsilon."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

from tvl.lints import lint_module, lint_pack
from tvl.realizations import analyze_realizations

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "spec/examples/realizations-1.8"
PACK_VERSIONS = ["1.3", "1.4", "1.5", "1.6", "1.7", "1.8", "1.9"]


def _base() -> dict:
    return {
        "tvl": {"module": "router.demo"},
        "environment": {"snapshot_id": "2026-12-01T00:00:00Z"},
        "evaluation_set": {"dataset": "demo"},
        "tvars": [{"name": "router.margin", "type": "float", "domain": {"range": [0, 1], "resolution": 0.5}}],
        "objectives": [{"name": "quality", "direction": "maximize"}],
        "promotion_policy": {"dominance": "epsilon_pareto", "alpha": 0.05, "min_effect": {"quality": 0.01}},
    }


def _codes(doc: dict) -> dict[str, str]:
    return {i["code"]: i["severity"] for i in lint_module(doc)}


# --- version 1.9: everything keyed to 1.8 holds -----------------------------------------------------------------------

@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.tvl.yml")), ids=lambda p: p.name)
def test_a_1_9_module_gets_the_same_findings_as_the_1_8_module(path: Path) -> None:
    doc18 = yaml.safe_load(path.read_text())
    assert doc18["tvl_version"] == "1.8"
    doc19 = copy.deepcopy(doc18)
    doc19["tvl_version"] = "1.9"
    assert lint_module(doc19) == lint_module(doc18)
    assert analyze_realizations(doc19).rows == analyze_realizations(doc18).rows
    assert analyze_realizations(doc19).applies


def test_1_8_constructs_are_not_refused_under_1_9_and_are_refused_below() -> None:
    doc = yaml.safe_load((EXAMPLES / "02-release-requirements-realized.tvl.yml").read_text())
    for version, refused in (("1.9", False), ("1.8", False), ("1.7", True)):
        doc["tvl_version"] = version
        assert ("declared_version_below_constructs" in {i["code"] for i in lint_module(doc)}) is refused, version


@pytest.mark.parametrize("version", PACK_VERSIONS)
def test_grammar_schema_and_lint_agree_on_pack_versions(version: str) -> None:
    pack = {"tvl_version": version, "pack": {"module": "acme.floors"}, "requirements": [], "monitors": []}
    schema = yaml.safe_load((ROOT / "spec/grammar/tvl-pack.schema.json").read_text())
    assert not list(Draft202012Validator(schema).iter_errors(pack))
    assert "declared_version_below_constructs" not in {i["code"] for i in lint_pack(pack)}
    ebnf = (ROOT / "spec/grammar/tvl.ebnf").read_text()
    rule = ebnf.split("tvl_pack", 1)[1].split("\n", 1)[0]
    assert f'\\"{version}\\"' in rule
    pack["tvl_version"] = "1.2"
    assert "declared_version_below_constructs" in {i["code"] for i in lint_pack(pack)}


def test_schema_copies_are_identical() -> None:
    for name in ("tvl.schema.json", "tvl-pack.schema.json"):
        original = (ROOT / "spec/grammar" / name).read_text()
        assert (ROOT / "vscode-tvl/schemas" / name).read_text() == original
        assert (ROOT / "editor_shared/vscode/schemas" / name).read_text() == original


# --- F-012: snapshot_id is an RFC 3339 timestamp ----------------------------------------------------------------------

@pytest.mark.parametrize("value", [
    "yesterday", "2026-12-01", "2026-13-01T00:00:00Z", "2026-12-01 00:00:00", "2026-12-01T00:00:00",
    "2026-00-10T00:00:00Z", "2026-12-00T00:00:00Z", "2026-12-32T00:00:00Z", "2026-02-29T00:00:00Z",
    "1900-02-29T00:00:00Z", "2026-04-31T00:00:00Z", "2026-12-01T24:00:00Z", "2026-12-01T00:60:00Z",
    "2026-12-01T00:00:61Z", "2026-12-01T00:00:00+24:00", "2026-12-01T00:00:00+02:60", "2026-12-01T00:00:00+0200",
    "2026-12-01T00:00:00.Z", "2026-12-01T00:00Z", "2026-12-01T00:00:00 Z", " 2026-12-01T00:00:00Z",
    "2026-12-01T00:00:00Z\n", "２０２６-12-01T00:00:00Z",
    # second 60 only at 23:59 UTC after the offset is applied
    "2016-12-31T23:58:60Z", "2016-12-31T22:59:60Z", "2016-12-31T23:59:60+01:00", "2016-12-31T23:59:60-01:00",
])
def test_snapshot_id_that_is_not_a_timestamp_is_an_error(value: str) -> None:
    doc = _base()
    doc["environment"]["snapshot_id"] = value
    assert _codes(doc).get("invalid_snapshot_id") == "error"


@pytest.mark.parametrize("value", [
    "2026-12-01T00:00:00Z", "2026-12-01T10:30:00+02:00", "2026-12-01T00:00:00.250Z",
    "2026-12-01t00:00:00z", "2026-12-01T00:00:00-05:30", "2026-12-01T00:00:00.1234567890Z",
    "2024-02-29T12:00:00Z", "0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z",
    "2016-12-31T23:59:60Z", "2016-12-31T23:59:60.5Z", "2017-01-01T01:59:60+02:00", "2016-12-31T18:59:60-05:00",
    "2016-12-31T23:59:60+00:00", "2016-12-31t23:59:60z",
])
def test_rfc3339_snapshot_ids_are_accepted(value: str) -> None:
    doc = _base()
    doc["environment"]["snapshot_id"] = value
    assert "invalid_snapshot_id" not in _codes(doc)


# --- F-023: the scope checks run for tuned variables ------------------------------------------------------------------

def test_tvar_scope_with_an_unknown_field_is_invalid_scope() -> None:
    doc = _base()
    doc["tvars"][0]["scope"] = {"team": "router"}
    assert _codes(doc).get("invalid_scope") == "error"


def test_tvar_scope_node_that_differs_from_the_dotted_prefix_warns() -> None:
    doc = _base()
    doc["tvars"][0]["scope"] = {"node": "other"}
    assert _codes(doc).get("scope_prefix_mismatch") == "warning"
    doc["tvars"][0]["scope"] = {"node": "router"}
    assert "scope_prefix_mismatch" not in _codes(doc)


# --- F-030: epsilon on an objective is refused by the lint as the schema refuses it -----------------------------------

def test_objective_epsilon_is_an_error() -> None:
    doc = _base()
    doc["objectives"][0]["epsilon"] = 0.01
    assert _codes(doc).get("legacy_objective_epsilon") == "error"
    schema = yaml.safe_load((ROOT / "spec/grammar/tvl.schema.json").read_text())
    assert list(Draft202012Validator(schema).iter_errors(doc))


# --- every declared language version is a known one (RFC 0015 section 2.9) ---------------------------------------------

def test_a_plain_module_declaring_an_unknown_version_is_an_error_and_absence_stays_allowed() -> None:
    doc = _base()
    assert "unknown_tvl_version" not in _codes(doc)
    for version in ("99.0", "1.65", "2.0", "1.10", "", "x"):
        doc["tvl_version"] = version
        assert _codes(doc).get("unknown_tvl_version") == "error", version
    for version in ("1.0", "1.3", "1.5", "1.6", "1.7", "1.8", "1.9"):
        doc["tvl_version"] = version
        assert "unknown_tvl_version" not in _codes(doc), version


def test_a_pack_declaring_an_unknown_version_is_an_error() -> None:
    pack = {"tvl_version": "99.0", "pack": {"module": "acme.floors"}, "requirements": [], "monitors": []}
    codes = {i["code"] for i in lint_pack(pack)}
    assert codes == {"unknown_tvl_version"}  # the version is the first finding: no construct-minimum finding beside it


def _run(argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> tuple[int, str]:
    import importlib
    import sys

    monkeypatch.setattr(sys, "argv", argv)
    try:
        importlib.import_module(argv[0].replace("-", "_").replace("tvl_", "tvl_tools.tvl_", 1) + ".cli").main()
        code = 0
    except SystemExit as exc:
        code = int(exc.code or 0)
    captured = capsys.readouterr()
    return code, captured.out + captured.err


@pytest.mark.parametrize("command", ["tvl-validate", "tvl-lint", "tvl-parse", "tvl-compose",
                                     "tvl-check-structural", "tvl-check-operational"])
def test_every_command_that_loads_a_module_refuses_an_unknown_declared_version(
        command: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    good = _base()
    good["tvl_version"] = "1.3"
    bad = copy.deepcopy(good)
    bad["tvl_version"] = "99.0"
    (tmp_path / "good.yml").write_text(yaml.safe_dump(good))
    (tmp_path / "bad.yml").write_text(yaml.safe_dump(bad))
    bad_code, bad_out = _run([command, str(tmp_path / "bad.yml")], monkeypatch, capsys)
    assert bad_code != 0 and "unknown_tvl_version" in bad_out, (command, bad_out)
    good_code, good_out = _run([command, str(tmp_path / "good.yml")], monkeypatch, capsys)
    assert "unknown_tvl_version" not in good_out, (command, good_out)


def test_the_gate_and_the_config_and_measurement_checks_load_through_the_same_check(tmp_path: Path) -> None:
    from tvl.errors import SchemaError
    from tvl.loader import load

    doc = _base()
    doc["tvl_version"] = "99.0"
    path = tmp_path / "bad.yml"
    path.write_text(yaml.safe_dump(doc))
    with pytest.raises(SchemaError, match="unknown_tvl_version"):
        load(path)


def test_version_1_6_is_known_and_reads_as_1_5() -> None:
    from tvl.versions import KNOWN_VERSIONS

    assert "1.6" in KNOWN_VERSIONS
    doc = _base()
    doc["tvl_version"] = "1.6"
    assert "unknown_tvl_version" not in _codes(doc)
    # runtime constructs of 1.5 (breach persistence) are accepted under 1.6 exactly as under 1.5
    runtime = yaml.safe_load((EXAMPLES / "02-release-requirements-realized.tvl.yml").read_text())
    findings = {}
    for version in ("1.5", "1.6"):
        runtime["tvl_version"] = version
        findings[version] = [(i["code"], i["path"]) for i in lint_module(runtime)]
    assert findings["1.5"] == findings["1.6"]
    assert any(code == "declared_version_below_constructs" for code, _ in findings["1.6"])  # 1.8 constructs refused


def _schedule_module(snapshot: str, anchor: str) -> dict:
    case = yaml.safe_load(
        (ROOT / "conformance/cases/runtime/conditions/schedule-anchor-valid-snapshot-with-zero-offset.yml").read_text())
    module = case["module"]
    module["environment"]["snapshot_id"] = snapshot
    module["responses"][0]["rules"][0]["trigger"]["schedule"]["anchor"] = anchor
    return module


@pytest.mark.parametrize("anchor,out_of_range", [
    ("2018-01-01T00:00:00Z", False),   # exactly one year after the instant after 23:59:59
    ("2018-01-01T00:00:01Z", True),
    ("2017-12-31T23:59:59Z", False),
])
def test_a_leap_second_snapshot_is_the_instant_after_59_for_the_schedule_anchor_limit(anchor: str, out_of_range: bool) -> None:
    module = _schedule_module("2016-12-31T23:59:60Z", anchor)
    codes = {i["code"] for i in lint_module(module)}
    assert "invalid_snapshot_id" not in codes
    assert ("schedule_anchor_out_of_range" in codes) is out_of_range


def test_the_snapshot_check_and_the_schedule_comparison_read_timestamps_with_one_function() -> None:
    from tvl.lints import _parse_rfc3339, parse_utc_instant

    assert _parse_rfc3339("2016-12-31T23:59:60Z") == _parse_rfc3339("2017-01-01T00:00:00Z")
    assert parse_utc_instant("2016-12-31T23:59:60Z") == _parse_rfc3339("2017-01-01T00:00:00Z")
    assert parse_utc_instant("2016-12-31T23:59:60+00:00") is None  # an anchor is a whole-second UTC instant with Z
    assert _parse_rfc3339("2016-12-31T23:59:60+00:00") is not None
    assert parse_utc_instant("2016-12-31T22:59:60Z") is None
