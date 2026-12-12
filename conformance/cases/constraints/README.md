# Constraint text cases (K01 to K20, RFC 0015 section 5)

One file per case. `tests/test_conformance_constraints.py` wraps `tvars` and `structural` in a
minimal module, then runs three tools over it and compares with `expect`:

- `structural`: `tvl-check-structural --json` (`exit`, `status`, `code`, `message_contains`, `assignment`).
- `validate`: the error codes of `tvl-validate` (`error_codes`, as a set).
- `configs`: `tvl-config-validate` for each assignment (`ok`, and the issue `codes` when not ok).

- `issues` (optional): the complete issue list as `[code, constraint_index, path]`, which the three tools must give identically.
- `operational` (optional): `check_operational` of the module (`ok`); `context` is the module's `environment.context` and `derived` its derived constraints.
- A `structural` item that is a mapping (`{when, then}`) is written as it is; a string is an `expr`.

`variant_structural` is a second spelling that must give the same `ok` for every configuration.
