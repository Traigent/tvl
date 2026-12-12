# Validation Phase 5: Advanced Type System and Promotion Policy

This directory contains conformance test examples for advanced TVL features:

## Type System Tests

| File | Description | Expected Result |
|------|-------------|-----------------|
| `tuple-product-semantics.tvl.yml` | Tuple type with product (Cartesian) semantics | VALID |
| `callable-registry-ref.tvl.yml` | Callable type with registry reference | WARNINGS `unverifiable_registry_domain`, `unverifiable_callable_type` (exit 2) |
| `empty-domain-error.tvl.yml` | Empty enum domain | ERROR `empty_domain` |

`tvl-validate` exits 2 on any warning or error, so a module with warnings is not VALID in the
sense of exit 0. Info diagnostics do not change the exit status.

Tuple implementation note: when tuple component domains use float ranges, include an explicit
`resolution` so the component can be enumerated deterministically.

## Promotion Policy Tests

| File | Description | Expected Result |
|------|-------------|-----------------|
| `banded-objective-tost.tvl.yml` | Banded objective with TOST | VALID |
| `banded-objective-invalid-bounds.tvl.yml` | Band with L >= U | ERROR `invalid_band_bounds` |
| `chance-constraint-valid.tvl.yml` | Valid chance constraint | VALID |
| `chance-constraint-invalid-threshold.tvl.yml` | Threshold > 1 | ERROR `invalid_chance_threshold` |
| `bh-adjustment.tvl.yml` | Benjamini-Hochberg adjustment | VALID |
| `multi-objective-epsilon.tvl.yml` | Multi-objective with per-objective epsilon | VALID |

## Coverage

These examples cover sections from the formal specification:

- **Appendix: Type System for TVL** - T-Tuple, T-Callable rules
- **Appendix: Statistical Procedures** - BH, TOST, Clopper-Pearson
- **Appendix: TVL Language Definition** - Policy YAML schema

## Running Tests

```bash
cd tvl/
pytest tests/test_type_system.py tests/test_promotion_policy.py -v
```
