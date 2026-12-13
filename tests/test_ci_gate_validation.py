"""Every full module gets schema and lint checks before a gate decision."""

import json
import sys
from pathlib import Path

import pytest
import yaml

from tvl_tools.tvl_ci_gate import cli

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "spec/examples/rag-support-bot.tvl.yml"
INCUMBENT = ROOT / "spec/measurements/rag-support-bot.incumbent.measure.yml"
CANDIDATE = ROOT / "spec/measurements/rag-support-bot.candidate.measure.yml"
CONFIG = ROOT / "spec/configurations/rag-support-bot.config.yml"


def _gate(path, monkeypatch, capsys):
    args = ["tvl-ci-gate", str(path), str(INCUMBENT), str(CANDIDATE), "--config", str(CONFIG)]
    monkeypatch.setattr(sys, "argv", [*args, "--json"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    return exc.value.code, json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("defect,expected", [("threshold", "invalid_chance_threshold"), ("min_effect", "missing_min_effect"), ("undeclared", "undeclared_tvar"), ("unknown_key", None), ("missing_policy", None)])
def test_gate_rejects_invalid_full_module(defect, expected, tmp_path, monkeypatch, capsys):
    doc = yaml.safe_load(MODULE.read_text())
    if defect == "threshold":
        doc["promotion_policy"]["chance_constraints"][0]["threshold"] = 5
    elif defect == "min_effect":
        doc["promotion_policy"]["min_effect"].pop("quality")
    elif defect == "undeclared":
        doc["constraints"]["structural"] = [{"expr": "unknown = 1"}]
    elif defect == "missing_policy":
        doc.pop("promotion_policy")
        doc["unknown_key"] = True
    else:
        doc["unknown_key"] = True
    path = tmp_path / "module.yml"
    path.write_text(yaml.safe_dump(doc))
    status, payload = _gate(path, monkeypatch, capsys)
    assert status == 2
    assert payload["ok"] is False and payload.get("decision") != "Promote"
    if expected:
        assert expected in {i["code"] for i in payload["issues"]}


def test_valid_full_module_still_promotes(monkeypatch, capsys):
    status, payload = _gate(MODULE, monkeypatch, capsys)
    assert status == 0 and payload["decision"] == "Promote"


def test_the_policy_only_form_no_longer_exists(tmp_path, monkeypatch, capsys):
    """A promotion policy alone is not a module: the gate takes the module, two bundles and --config."""
    for args in (
        ["tvl-ci-gate", str(INCUMBENT), str(CANDIDATE), "--policy", str(MODULE), "--json"],
        ["tvl-ci-gate", str(INCUMBENT), str(CANDIDATE), "--config", str(CONFIG), "--json"],
        ["tvl-ci-gate", str(MODULE), str(INCUMBENT), str(CANDIDATE), "--json"],
    ):
        monkeypatch.setattr(sys, "argv", args)
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2
        assert "decision" not in capsys.readouterr().out
