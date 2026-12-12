"""The language versions a document may declare (RFC 0015 section 2.9).

One check serves every command that loads a module or a pack: a declared ``tvl_version`` must be a known one.
A document that declares none stays valid where it was valid before.
"""

from __future__ import annotations

from typing import Any, Dict, List

from .errors import SchemaError

#: Language versions that exist. 1.6 was never a language version (the package version is not the language version).
KNOWN_VERSIONS = frozenset({"1.0", "1.1", "1.2", "1.3", "1.4", "1.5", "1.6", "1.7", "1.8", "1.9"})


def declared_version_issues(doc: Any) -> List[Dict[str, Any]]:
    """Lint issues for an explicitly declared version that is not a known one (empty when the key is absent or known).

    A key that is present with a null value is declared, and it is not a known version."""
    if not isinstance(doc, dict) or "tvl_version" not in doc:
        return []
    value = doc["tvl_version"]
    known = (
        isinstance(value, str) and value in KNOWN_VERSIONS
        or type(value) in (int, float) and str(value) in KNOWN_VERSIONS
    )
    if known:
        return []
    return [
        {
            "code": "unknown_tvl_version",
            "message": "tvl_version is not a known language version; the known versions are "
            + ", ".join(sorted(KNOWN_VERSIONS)),
            "path": ["tvl_version"],
            "severity": "error",
        }
    ]


def check_declared_version(doc: Any) -> None:
    """Raise ``SchemaError`` (code ``unknown_tvl_version``) when ``doc`` declares an unknown language version."""
    issues = declared_version_issues(doc)
    if issues:
        err = SchemaError(f"unknown_tvl_version: {issues[0]['message']}")
        err.code = "unknown_tvl_version"  # type: ignore[attr-defined]
        raise err
