"""Characterization tests for the measurement-bundle checks in ``tvl.measurement``.

Pins the exact return values (issue dicts, their order and messages) and the
exceptions raised by ``normalize_measurement_bundle``, ``_evaluate_objectives``,
``_evaluate_chance`` and ``_evaluate_promotion_readiness`` so a
behaviour-preserving refactor cannot reword, reorder, drop or add an issue."""

# Expected values were recorded from the unchanged source before refactoring.

from __future__ import annotations

import copy

import pytest

from tvl import measurement
from tvl.measurement import (
    _evaluate_chance,
    _evaluate_objectives,
    _evaluate_promotion_readiness,
    normalize_measurement_bundle,
)

FUNCS = {
    "normalize": normalize_measurement_bundle,
    "objectives": _evaluate_objectives,
    "chance": _evaluate_chance,
    "readiness": _evaluate_promotion_readiness,
}


def normalize(value):
    return value


CASES = [('obj_empty_module', 'objectives', ({}, {}), {}, ('ok', [])),
 ('obj_none_sections',
  'objectives',
  ({'objectives': None}, {'legacy_objectives': None, 'objective_values': None}),
  {},
  ('ok', [])),
 ('obj_direction_not_str',
  'objectives',
  ({'objectives': [{'direction': 3, 'name': 'a'}]},
   {'objective_values': {'a': {'mean': 1, 'n': 2, 'std': 0}}}),
  {},
  ('raises', 'AttributeError', "'int' object has no attribute 'lower'")),
 ('obj_band_not_mapping',
  'objectives',
  ({'objectives': [{'band': [1, 2], 'name': 'a'}]},
   {'objective_values': {'a': {'mean': 1, 'n': 2, 'std': 0}}}),
  {},
  ('raises', 'AttributeError', "'list' object has no attribute 'get'")),
 ('obj_slo_not_mapping',
  'objectives',
  ({'objectives': [{'name': 'a', 'slo': 3}]},
   {'objective_values': {'a': {'mean': 1, 'n': 2, 'std': 0}}}),
  {},
  ('raises', 'AttributeError', "'int' object has no attribute 'get'")),
 ('obj_band_incomparable',
  'objectives',
  ({'objectives': [{'band': {'target': ['x', 'y']}, 'name': 'a'}]},
   {'objective_values': {'a': {'mean': 1, 'n': 2, 'std': 0}}}),
  {},
  ('raises', 'TypeError', 'a band edge or threshold must be a number')),
 ('obj_direction_checked_before_band',
  'objectives',
  ({'objectives': [{'band': [1], 'direction': 1, 'name': 'a'}]},
   {'objective_values': {'a': {'mean': 1, 'n': 2, 'std': 0}}}),
  {},
  ('raises', 'AttributeError', "'int' object has no attribute 'lower'")),
 ('obj_band_then_slo_errors_band_first',
  'objectives',
  ({'objectives': [{'band': 7, 'name': 'a', 'slo': 3}]},
   {'objective_values': {'a': {'mean': 1, 'n': 2, 'std': 0}}}),
  {},
  ('raises', 'AttributeError', "'int' object has no attribute 'get'")),
 ('obj_unhashable_name',
  'objectives',
  ({'objectives': [{'name': ['l']}]}, {}),
  {},
  ('raises', 'TypeError', "unhashable type: 'list'")),
 ('obj_both_bounds_one_none',
  'objectives',
  ({'objectives': [{'band': {'target': {'center': None, 'tol': 1}}, 'name': 'a'}]},
   {'objective_values': {'a': {'mean': 1, 'n': 2, 'std': 0}}}),
  {},
  ('ok', [])),
 ('obj_boundaries_inclusive',
  'objectives',
  ({'objectives': [{'band': {'target': [0.2, 0.4]}, 'name': 'at_high'},
                   {'band': {'target': [0.2, 0.4]}, 'name': 'at_low'},
                   {'band': {'target': {'center': 1, 'tol': 1}}, 'name': 'at_dict_edge'},
                   {'direction': 'minimize', 'name': 'slo_min_eq', 'slo': {'threshold': 5}},
                   {'direction': 'maximize', 'name': 'slo_max_eq', 'slo': {'threshold': 5}}]},
   {'objective_values': {'at_dict_edge': {'mean': 2, 'n': 2, 'std': 0},
                         'at_high': {'mean': 0.4, 'n': 2, 'std': 0},
                         'at_low': {'mean': 0.2, 'n': 2, 'std': 0},
                         'slo_max_eq': {'mean': 5, 'n': 2, 'std': 0},
                         'slo_min_eq': {'mean': 5, 'n': 2, 'std': 0}}}),
  {},
  ('ok', [])),
 ('chance_all_branches',
  'chance',
  ({'promotion_policy': {'chance_constraints': ['junk',
                                                {'threshold': 0.1},
                                                {'name': ''},
                                                {'name': 'missing', 'threshold': 0.1},
                                                {'confidence': 0.9,
                                                 'name': 'passes',
                                                 'threshold': 0.2},
                                                {'name': 'fails', 'threshold': 0.01},
                                                {'name': 'defaults'},
                                                {'name': 'no_trials', 'threshold': 0.5}]}},
   {'chance_outcomes': {'defaults': {'trials': 1000, 'violations': 0},
                        'fails': {'trials': 20, 'violations': 5},
                        'no_trials': {'trials': 0, 'violations': 0},
                        'passes': {'trials': 100, 'violations': 0}}}),
  {},
  ('ok',
   [{'code': 'missing_measurement', 'constraint': 'missing', 'message': 'Chance outcome missing'},
    {'code': 'chance_violation',
     'constraint': 'fails',
     'message': 'ci_upper (0.4556) > threshold (0.01)'},
    {'code': 'chance_violation',
     'constraint': 'defaults',
     'message': 'ci_upper (0.0030) > threshold (0.0)'},
    {'code': 'zero_trials',
     'constraint': 'no_trials',
     'message': 'zero_trials: chance constraint check is undefined with no trials'}])),
 ('chance_empty', 'chance', ({}, {}), {}, ('ok', [])),
 ('chance_none_policy',
  'chance',
  ({'promotion_policy': None}, {'chance_outcomes': None}),
  {},
  ('ok', [])),
 ('chance_none_list',
  'chance',
  ({'promotion_policy': {'chance_constraints': None}}, {}),
  {},
  ('ok', [])),
 ('chance_policy_not_mapping',
  'chance',
  ({'promotion_policy': ['x']}, {}),
  {},
  ('raises', 'AttributeError', "'list' object has no attribute 'get'")),
 ('ready_empty',
  'readiness',
  ({}, {}),
  {},
  ('ok',
   [{'code': 'evidence_mismatch',
     'message': 'The bundle does not declare module_id.',
     'path': 'candidate.module_id'}])),
 ('ready_policy_calibration',
  'readiness',
  ({'promotion_policy': {'require_calibration': {'enabled': True}}}, {}),
  {},
  ('ok',
   [{'code': 'calibration_evidence_unsupported',
     'message': 'This module requires calibration certificates, but the current measurement bundle '
                'and tvl-ci-gate contract cannot validate them.'},
    {'code': 'evidence_mismatch',
     'message': 'The bundle does not declare module_id.',
     'path': 'candidate.module_id'}])),
 ('ready_policy_calibration_disabled',
  'readiness',
  ({'promotion_policy': {'require_calibration': {'enabled': 0}}}, {}),
  {},
  ('ok',
   [{'code': 'evidence_mismatch',
     'message': 'The bundle does not declare module_id.',
     'path': 'candidate.module_id'}])),
 ('ready_cvar_calibration',
  'readiness',
  ({'cvars': ['junk',
              {'name': 'c'},
              {'governance': None},
              {'governance': {'require_calibration': 1}}]},
   {}),
  {},
  ('ok',
   [{'code': 'calibration_evidence_unsupported',
     'message': 'This module requires calibration certificates, but the current measurement bundle '
                'and tvl-ci-gate contract cannot validate them.'},
    {'code': 'evidence_mismatch',
     'message': 'The bundle does not declare module_id.',
     'path': 'candidate.module_id'}])),
 ('ready_cvar_no_calibration',
  'readiness',
  ({'cvars': [{'governance': {'require_calibration': False}}]}, {}),
  {},
  ('ok',
   [{'code': 'calibration_evidence_unsupported',
     'message': 'This module requires calibration certificates, but the current measurement bundle '
                'and tvl-ci-gate contract cannot validate them.'},
    {'code': 'evidence_mismatch',
     'message': 'The bundle does not declare module_id.',
     'path': 'candidate.module_id'}])),
 ('ready_module_mismatch',
  'readiness',
  ({'tvl': {'module': 'a'}}, {'module_id': 'b'}),
  {},
  ('ok',
   [{'code': 'evidence_mismatch',
     'message': 'The declared module_id differs from the module.',
     'path': 'candidate.module_id'}])),
 ('ready_module_match',
  'readiness',
  ({'tvl': {'module': 'a'}}, {'module_id': 'a'}),
  {},
  ('ok', [])),
 ('ready_module_only_measured',
  'readiness',
  ({'tvl': None}, {'module_id': 'b'}),
  {},
  ('ok',
   [{'code': 'evidence_mismatch',
     'message': 'The declared module_id differs from the module.',
     'path': 'candidate.module_id'}])),
 ('ready_module_only_expected',
  'readiness',
  ({'tvl': {'module': 'a'}}, {'module_id': ''}),
  {},
  ('ok',
   [{'code': 'evidence_mismatch',
     'message': 'The declared module_id differs from the module.',
     'path': 'candidate.module_id'}])),
 ('ready_full',
  'readiness',
  ({'cvars': [{'governance': {'require_calibration': True}}],
    'objectives': ['junk',
                   {'direction': 'x'},
                   {'name': ''},
                   {'name': 'samples'},
                   {'name': 'stats'},
                   {'name': 'partial'},
                   {'name': 'empty_samples'},
                   {'name': 'absent'},
                   {'name': 'notdict'}],
    'promotion_policy': {'chance_constraints': ['junk',
                                                {'threshold': 1},
                                                {'name': ''},
                                                {'name': 'ok'},
                                                {'name': 'missing'},
                                                {'name': 'partial'},
                                                {'name': 'notdict'}],
                         'require_calibration': {'enabled': True}},
    'tvl': {'module': 'm'}},
   {'chance_outcomes': {'notdict': 3,
                        'ok': {'trials': 0, 'violations': 0},
                        'partial': {'violations': 1}},
    'module_id': 'other',
    'objective_values': {'empty_samples': {'samples': []},
                         'notdict': [1],
                         'partial': {'mean': 1, 'std': 1},
                         'samples': {'samples': [1]},
                         'stats': {'mean': 0, 'n': 0, 'std': 0}}}),
  {},
  ('ok',
   [{'code': 'calibration_evidence_unsupported',
     'message': 'This module requires calibration certificates, but the current measurement bundle '
                'and tvl-ci-gate contract cannot validate them.'},
    {'code': 'evidence_mismatch',
     'message': 'The declared module_id differs from the module.',
     'path': 'candidate.module_id'},
    {'code': 'missing_statistical_evidence',
     'message': 'Promotion gate requires objective_values.absent to provide samples or mean/std/n '
                '(exactly one form).',
     'objective': 'absent'},
    {'code': 'missing_chance_counts',
     'constraint': 'missing',
     'message': "Promotion gate requires chance_outcomes.missing to provide 'violations' and "
                "'trials'."},
    {'code': 'missing_chance_counts',
     'constraint': 'partial',
     'message': "Promotion gate requires chance_outcomes.partial to provide 'violations' and "
                "'trials'."},
    {'code': 'contradictory_counts',  # RFC 0015 2.4: a supplied outcome that is not a mapping is malformed, not absent
     'constraint': 'notdict',
     'message': 'A count must be a non-negative integer, and violations may not exceed trials.',
     'path': 'chance_outcomes.notdict'}])),
 ('ready_none_sections',
  'readiness',
  ({'cvars': None, 'objectives': None, 'promotion_policy': None},
   {'chance_outcomes': None, 'objective_values': None}),
  {},
  ('ok',
   [{'code': 'evidence_mismatch',
     'message': 'The bundle does not declare module_id.',
     'path': 'candidate.module_id'}])),
 ('ready_require_calibration_not_mapping',
  'readiness',
  ({'promotion_policy': {'require_calibration': [1]}}, {}),
  {},
  ('raises', 'AttributeError', "'list' object has no attribute 'get'")),
 ('ready_governance_not_mapping',
  'readiness',
  ({'cvars': [{'governance': [1]}]}, {}),
  {},
  ('raises', 'AttributeError', "'list' object has no attribute 'get'"))]


@pytest.mark.parametrize("case_id,fn,args,kwargs,expected", CASES, ids=[c[0] for c in CASES])
def test_pinned_case(case_id, fn, args, kwargs, expected):
    func = FUNCS[fn]
    args = copy.deepcopy(args)
    kwargs = copy.deepcopy(kwargs)
    if expected[0] == "raises":
        with pytest.raises(Exception) as info:
            func(*args, **kwargs)
        assert type(info.value).__name__ == expected[1]
        assert str(info.value) == expected[2]
    else:
        assert normalize(func(*args, **kwargs)) == expected[1]


def test_chance_without_statistical_runtime(monkeypatch):
    monkeypatch.setattr(measurement, "SCIPY_AVAILABLE", False)
    module = {"promotion_policy": {"chance_constraints": [{"name": "s"}]}}
    assert _evaluate_chance(module, {}) == [
        {
            "code": "missing_statistical_runtime",
            "message": (
                "scipy is required to evaluate chance constraints from violation counts. "
                "Install the runtime dependencies before using this command."
            ),
        }
    ]
    # No named constraint -> no runtime requirement, empty result.
    assert _evaluate_chance({"promotion_policy": {"chance_constraints": [{"x": 1}]}}, {}) == []


def test_chance_forwards_arguments_and_default_reason(monkeypatch):
    calls = []

    class _Result:
        def __init__(self, verdict, reason):
            self.verdict = verdict
            self.reason = reason

    results = iter([_Result("fail", ""), _Result("pass", "ignored"), _Result("inconclusive", "why")])

    def fake(**kwargs):
        calls.append(kwargs)
        return next(results)

    monkeypatch.setattr(measurement, "evaluate_chance_constraint", fake)
    module = {"promotion_policy": {"chance_constraints": [
        {"name": "a"},
        {"name": "b", "threshold": 0.3, "confidence": 0.8},
        {"name": "c", "threshold": None},
    ]}}
    outcomes = {"chance_outcomes": {"a": {"v": 1}, "b": {"v": 2}, "c": {"v": 3}}}
    assert _evaluate_chance(module, outcomes) == [
        {"constraint": "a", "code": "chance_violation", "message": "Chance constraint failed"},
        {"constraint": "c", "code": "chance_violation", "message": "why"},
    ]
    assert calls == [
        {"name": "a", "outcome": {"v": 1}, "threshold": 0.0, "confidence": 0.95},
        {"name": "b", "outcome": {"v": 2}, "threshold": 0.3, "confidence": 0.8},
        {"name": "c", "outcome": {"v": 3}, "threshold": None, "confidence": 0.95},
    ]
