"""CITATION.cff names the same version as pyproject.toml."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _value(path: str, pattern: str) -> str:
    match = re.search(pattern, (ROOT / path).read_text(encoding="utf-8"), re.M)
    assert match, path
    return match.group(1)


def test_citation_version_equals_package_version() -> None:
    assert _value("CITATION.cff", r"^version:\s*(\S+)") == _value(
        "pyproject.toml", r'^version\s*=\s*"([^"]+)"'
    )
