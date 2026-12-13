"""Every example under ``spec/examples`` validates, except the ones that exist to show a finding."""
from __future__ import annotations

import contextlib
import io
from pathlib import Path

import pytest

from tvl_tools.tvl_validate.cli import main

ROOT = Path(__file__).resolve().parents[1] / "spec" / "examples"
EXPECTED = Path(__file__).resolve().parent / "fixtures" / "examples_with_findings.txt"
EXAMPLES = sorted(str(path.relative_to(ROOT)) for path in ROOT.rglob("*.tvl.yml"))
WITH_FINDINGS = {line for line in EXPECTED.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")}


def _exit_code(name: str, monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr("sys.argv", ["tvl-validate", str(ROOT / name)])
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            main()
            return 0
        except SystemExit as exc:
            return int(exc.code or 0)


def test_the_list_names_existing_examples() -> None:
    assert EXAMPLES
    assert WITH_FINDINGS <= set(EXAMPLES)


@pytest.mark.parametrize("name", EXAMPLES)
def test_example_validates_or_is_listed(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert (_exit_code(name, monkeypatch) != 0) == (name in WITH_FINDINGS)
