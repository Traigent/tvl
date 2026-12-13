"""Samples given as NumPy arrays must be handled like lists."""

from __future__ import annotations

import pytest

np = pytest.importorskip("numpy")

from tvl.promotion import ObjectiveSpec, _test_objective  # noqa: E402

SPEC = ObjectiveSpec(name="acc", direction="maximize", epsilon=0.0)


def _verdict(inc, cand):
    return _test_objective(SPEC, inc, cand)


def test_numpy_array_samples_do_not_raise_on_both_arms():
    rng = np.random.default_rng(0)
    inc = {"samples": rng.normal(0.7, 0.01, 30)}
    cand = {"samples": rng.normal(0.8, 0.01, 30)}
    assert _verdict(inc, cand).verdict == _verdict(
        {"samples": inc["samples"].tolist()}, {"samples": cand["samples"].tolist()}
    ).verdict


def test_empty_numpy_array_is_not_evidence():
    from tests.gate_inputs import schema_error

    with schema_error():
        _verdict({"samples": np.array([])}, {"samples": [0.9, 0.91]})


def test_numpy_samples_and_stated_statistics_are_two_forms():
    from tests.gate_inputs import schema_error

    with schema_error():
        _verdict({"samples": np.array([0.5, 0.6, 0.55])}, {"mean": 0.9, "std": 0.01, "n": 30})
