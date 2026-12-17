# RFC 0015 — The gate judges the whole contract: a valid candidate, evidence from the named evaluation, one evidence form

| | |
|---|---|
| **Status** | **Accepted** 2026-12-13 |
| **Target language version** | TVL 1.9 (this RFC states breaks; it is not a conservative extension of 1.8) |
| **Tracking** | to be linked when a pull request exists |
| **Builds on** | RFC 0001 (Accepted: strict evidence mode, §3.6); RFC 0003 (Accepted: packs and floors, §9.4); RFC 0013 (Accepted: `evaluation_set.holdout`) |
| **Companion** | `formalization/tvl-formal-semantics.md` §2.6, §9.7 (Definition 9.11), §10.5, Appendix B; `spec/promotion-gate-io.md`; `spec/grammar/tvl.ebnf` |
| **Conformance** | `conformance/cases/promotion-gate/*.yml` and `conformance/cases/constraints/*.yml` (§5) |

Existing-text handles: `G` = `spec/promotion-gate-io.md`; `S` = `formalization/tvl-formal-semantics.md`;
`R1`, `R3`, `R13` = RFCs 0001, 0003 and 0013 in this directory.

## 1. Motivation

Definition 9.11 of the formal semantics says a candidate is promoted only if it is valid, acceptable and dominates the
incumbent. The gate (`tvl-ci-gate`, `G`) decided on statistics alone. In particular:

- It never read the candidate's settings. A candidate that broke a structural constraint, or a module that no setting
  can satisfy, could still be promoted.
- It did not check which evaluation set or environment snapshot the numbers came from. Bundles from any run were
  accepted for any module.
- An objective entry could carry several forms at once, and extra keys such as `p_value` and `delta` were accepted.
  A different part of the code could read a different form from the one the readiness check had accepted.
- A monitor that matched an organisation floor could raise `min_samples` so high that it never reported a verdict.
- Constraint text was read more loosely than the grammar says: `==`, `True`, `False` and unquoted words were accepted,
  chained `=>` and exponent literals were refused, and the EBNF did not describe any of this.
- Composing packs gave one answer in `tvl-compose` and another in `tvl-compile-runtime`.

This RFC makes the gate, the grammar and the formal semantics say the same thing, and states each break.

## 2. Design

Each part below states what was accepted before, what happens now, the exact code, the exit code, and one short valid
and one invalid example. In 1.9 the rules apply to every accepted `tvl_version`: nothing is keyed to a version below
1.9, and anything that holds for exactly 1.8 holds for 1.9 (§2.9).

Exit codes: `tvl-ci-gate` exits 0 only for `Promote` and 2 for everything else. `tvl-config-validate` exits 5 for an
invalid configuration, as before.

### 2.1 The order of checks

`tvl-ci-gate` runs these steps in order. Each step reports all of its own issues. The first step that fails decides the
outcome and later steps do not run.

| Step | Check | Failure outcome |
|------|-------|-----------------|
| 0 | the module loads and passes its lint errors | existing error object (`issues` = lint issues), exit 2 |
| 1 | **schema**: module, configuration and both bundles are well formed | schema error: `{"ok": false, "error": ..., "issues": [...]}`, no `code`, no `decision`, exit 2 |
| 2 | **candidate validity** (§2.2) | code `invalid_configuration`, exit 2, no `decision` |
| 3 | **evidence identity** (§2.3) | code `evidence_mismatch`, exit 2, no `decision` |
| 4 | **evidence form** (§2.4): readiness of the evidence | `readiness_issues`, exit 2, no `decision` (existing object) |
| 5 | **statistics**: the decision of `G` §5 | `Error`, `Reject`, `NoDecision` or `Promote` |

In step 5 the existing order of `G` §5 holds: `Error` (an undefined check), then `Reject`, then `NoDecision`, then
`Promote`. `Reject` wins over a passing dominance test. A step 2, 3 or 4 failure is not a `Reject`: no statistic was
computed. Definition 9.11 states the same order (`S` §9.7).

### 2.2 Candidate validity (Definition 9.11, `Valid`)

**Before.** `tvl-ci-gate <module> <incumbent> <candidate>` never read the candidate's settings. A two-file form
`tvl-ci-gate <incumbent> <candidate> --policy <policy>` ran with no module at all and printed the warning
`deprecated_ci_gate_policy_flag`.

**Now.**

```bash
tvl-ci-gate <module> <incumbent-bundle> <candidate-bundle> --config <candidate-config> [--json]
```

- `--config` is required. The two-file form and `--policy` are removed (no warning, no alias). A call without the module,
  without `--config`, or with `--policy` is a usage error of the argument parser: exit 2, no diagnostic code, no
  `decision`.
- The module is read as given. When organisation packs apply, pass the composed module (`tvl-compose`).
- Before any statistic, the gate checks `Valid(candidate, M)` (`S` Definition 6.4): domain membership, structural
  constraints, and derived (operational) preconditions against the module's pinned environment. Exploration budgets are
  not part of this check. There is no solver call: a valid candidate is a witness that the module is satisfiable.
- Any failed check, and any check that cannot be evaluated, gives the error below. The gate lists every issue found. It
  never decides on a candidate it could not validate.

Configuration file shape (existing, `spec/configurations/*.config.yml`):

```yaml
config_id: demo.default
module_id: demo.gate
assignments:
  model: small
  retries: 3
```

The error object (JSON, with `--json`; without it the same `code` and `error` lines are printed):

```json
{
  "ok": false,
  "code": "invalid_configuration",
  "error": "invalid_configuration: the candidate configuration is not valid for the module",
  "issues": [
    {"code": "constraint_failed", "constraint_index": 0, "message": "Structural constraint violated"}
  ],
  "warnings": []
}
```

- `code` is the string `invalid_configuration`. There is no `decision` key. `issues` is a non-empty list.
- Each issue has `code` and `message`, and one of `path` (the variable name or the bundle field) or `constraint_index`.
- The configuration declares `module_id`, and it is the module's (`tvl.module`), compared directly with no trimming or
  defaulting. A configuration without `module_id`, with an empty or blank one, with one that is not text, or with
  another one, is the issue `module_mismatch` at path `module_id`: the gate never judges a configuration that does not
  name its module. `tvl-config-validate` makes the same check with the same function and also refuses a configuration
  without `module_id`. The configuration and bundle schemas require `module_id` to be a non-empty string, so on the
  command line an empty `module_id` is a schema error (step 1), not a `module_mismatch`; the library functions, which
  do not read the schema, report it as `module_mismatch`.
- Issue codes: `module_mismatch`, `missing_assignment`, `unknown_assignment`, `domain_violation`, `constraint_failed`,
  `derived_constraint_violation`, the constraint parse codes of `tvl-config-validate` (for example
  `invalid_structural_expression`), and the new codes `configuration_unevaluable`, `config_digest_missing`,
  `config_digest_mismatch`, `duplicate_assignment_path` and `assignment_number_inexact`.
- `configuration_unevaluable` is a check that cannot be evaluated (a registry or callable domain that is not resolved,
  or an environment symbol that is missing). It is never read as a pass.
- Messages name the check and the path. They never repeat a configuration value.

**The configuration digest.** The candidate bundle must prove which settings it measured. `tvl-config-validate --json`
prints a top-level `config_digest` for a valid configuration. The gate computes the same digest from `--config` and
compares it with `evaluation.config_digest` of the candidate bundle (§2.3 gives the block).

- Input: the mapping under the key `assignments` of the configuration file, as parsed. Nothing is added, coerced or
  renamed: `1` and `1.0` are different values, nested mappings stay nested, booleans stay booleans. `config_id`,
  `module_id` and `metadata` are not part of it.
- Computation: `tvl.canonical.canonical_json_digest(assignments)`, that is the lowercase hexadecimal SHA-256 of the
  UTF-8 bytes of `json.dumps(assignments, sort_keys=True, indent=2, ensure_ascii=True) + "\n"` (`canonical_json_bytes`).
- Form: exactly 64 lowercase hexadecimal characters, with no `sha256:` prefix. A digest with any other character, a
  trailing newline included, is malformed.
- The assignments must denote one setting, so two things are refused wherever a configuration is read (the load of
  `--config` in every command, and the library functions `validate_configuration` and `candidate_validity_issues`):
  - `duplicate_assignment_path`: two entries flatten to one variable path, as `tuning.retries: 3` beside
    `tuning: {retries: 2}`. Which value would count depends on the order of the keys, so no order is accepted. The same
    holds for any other mapping the tools flatten into dotted paths (a legacy mapping of declarations, the pinned
    `environment.context`).
  - `assignment_number_inexact`: a number whose exact decimal text is not the value its canonical JSON form gives
    (more significant digits than a binary64 float holds, or a value that is not finite). Two such settings, for example
    `0.1` and `0.100000000000000001`, would share one digest. The digest format does not change. Ordinary numbers
    (`0.1`, `1e-3`, `1.50`) give the value their JSON form gives and are accepted.
- A candidate bundle without `evaluation.config_digest`: issue `config_digest_missing`, path
  `candidate.evaluation.config_digest`. A different digest: issue `config_digest_mismatch`, same path. Both are step 2
  issues and give `invalid_configuration`.

Valid and invalid example (module `demo.gate` of §5, constraint `model = large => retries <= 2`):

```yaml
# valid: model small, retries 3
assignments: { model: small, retries: 3 }
```

```yaml
# invalid: model large with retries 3 -> issue constraint_failed, code invalid_configuration, exit 2
assignments: { model: large, retries: 3 }
```

The library function `epsilon_pareto_gate` stays the statistical part (Acceptable and StatDominates). Its docstring and
`G` say it does not check `Valid`, the evidence identity, the readiness of the bundles or the binding of a monitor's `n` to
the Holdout count, and list the checks a direct caller must run first. `tvl-measure-validate` applies the same configuration and digest checks when it is
given a module and a configuration.

### 2.3 Evidence identity

**Before.** Nothing checked which evaluation set, seed, dataset digest or environment snapshot a bundle was measured on.

**Now.** The incumbent bundle and the candidate bundle must each carry an `evaluation` block. It extends the existing
bundle (`spec/grammar/tvl-measurement.schema.json`; `R13` §2.3 gives `evaluation_set.holdout`).

```yaml
evaluation:
  dataset: demo_holdout           # string, required (step 3)
  seed: 11                        # integer, required iff the module pins it for that set
  digest: "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
                                  # string, required iff the module pins it for that set
  snapshot_id: "2026-12-01T00:00:00Z"   # string, required (step 3)
  config_digest: "d10b629ce0cab8ef72077030f555b1fce3852009932c1e8ff40446bb9b6edd2b"
                                  # 64 lowercase hex; required on the candidate (step 2); never read on the incumbent
```

- The schema (step 1) makes `evaluation` an object with exactly these five optional keys and no others. `dataset`,
  `digest` and `snapshot_id` are strings, `seed` is an integer, `config_digest` matches `^[0-9a-f]{64}$`. The schema does
  not require any of them: whether a key is needed depends on the module.
- The expected values come from the module. The **evaluation set** is `evaluation_set.holdout` when the module declares
  one, else `evaluation_set`. Expected `dataset` is that set's `dataset`. Expected `seed` and `digest` are that set's
  `seed` and `digest` when it declares them (`evaluation_set` has no `digest`). Expected `snapshot_id` is
  `environment.snapshot_id`.
- Step 3 compares each of `dataset`, `snapshot_id` and, when pinned, `seed` and `digest`, in both bundles, with the
  module. A key that is missing, or whose value differs, is an issue with code `evidence_mismatch` and path
  `<role>.evaluation.<key>` (`role` is `incumbent` or `candidate`). A key the module does not pin is not compared.
  Comparison is exact string or integer equality. The messages do not repeat either value.
- Each bundle declares `module_id`, and it is the module's. A bundle without `module_id`, or with another one, is an
  `evidence_mismatch` at path `<role>.module_id`. This replaces the readiness issue `measurement_module_mismatch`, which
  was raised only when a different `module_id` was present.
- A bundle with no `evaluation` block at all is an `evidence_mismatch` for every key the module requires. On the
  candidate bundle, the missing `config_digest` is reported first, in step 2.
- The result is `{"ok": false, "code": "evidence_mismatch", "error": "evidence_mismatch: ...", "issues": [...]}`, exit 2,
  no `decision`. The shape is that of §2.2.

**What this proves.** Nothing. The block is the producer's declaration. The gate cannot see how the numbers were
produced, cannot recompute the digest of a dataset, and cannot tell a true declaration from a copied one. The check
catches mistakes (a bundle from another module, another dataset, another snapshot or other settings). It does not stop a
producer who writes the right values and measures something else. `G`, the README and the integration guide say so.

Valid and invalid example:

```yaml
# valid: matches module demo.gate (holdout demo_holdout, seed 11, snapshot 2026-12-01T00:00:00Z)
evaluation: { dataset: demo_holdout, seed: 11, digest: "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", snapshot_id: "2026-12-01T00:00:00Z" }
```

```yaml
# invalid: the tuning set was used instead of the holdout -> evidence_mismatch at incumbent.evaluation.dataset
evaluation: { dataset: demo_tuning, seed: 11, digest: "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", snapshot_id: "2026-12-01T00:00:00Z" }
```

### 2.4 One evidence form

**Before.** An objective entry could hold samples, statistics, or both, and could carry other keys. A stated `mean/std/n`
next to samples was cross-checked, and a contradiction gave `NoDecision`. `p_value` and `delta` in an entry could replace
the computed test, and a missing `std` could be read as 0. `n` could be 1. `paired: true` fell back to Welch's test when
the samples did not allow a paired test. The deprecated top-level maps `objectives` and `chance` were accepted with
warnings.

**Now.** In `objective_values.<name>`, an entry is a closed object of exactly one of two forms.

Samples form:

```yaml
accuracy:
  samples: [0.81, 0.79, 0.84]   # array of finite numbers, at least one
  paired: false                 # optional boolean; read from the candidate entry
```

Summary form:

```yaml
accuracy:
  mean: 0.91     # finite number, required
  std: 0.04      # finite number >= 0, required
  n: 50          # integer >= 2, required
```

- Never both: an entry with `samples` and any of `mean`, `std`, `n` is a schema error (step 1). Any other key, including
  `p_value` and `delta`, is a schema error. `paired` is allowed only with `samples`.
- Schema errors use the existing object: `{"ok": false, "error": ..., "issues": [{"path": ..., "message": ...}]}`. They
  have no `code` and no `decision`. Exit 2.
- The deprecated top-level `objectives` and `chance` maps and the top-level `summary` are removed from the bundle schema
  and are schema errors, and so are the warnings `deprecated_measurement_objectives`, `deprecated_measurement_chance`,
  `legacy_chance_not_convertible` and `deprecated_ci_gate_policy_flag`. Chance counts come only from
  `chance_outcomes`. A `trials` of 0 is a schema error.
- **Both arms of one objective use the same form** (step 4). Otherwise the readiness issue is `mixed_evidence_form`,
  path `<objective>`. Nothing is dropped and no value defaults to 0. A module objective with no entry in either bundle
  is `missing_statistical_evidence` (existing).
- `paired: true` on the candidate entry needs `samples` on both arms, of equal length. Otherwise the readiness issue is
  `paired_evidence_invalid`, path `<objective>`. `paired` absent or `false` means Welch's test, as before.
- **A banded objective follows the same rules.** Both arms are in one form and `paired` needs equal-length samples,
  whatever the objective's kind. A banded objective missing from either arm is missing evidence on the library path
  too: it never promotes (an out-of-band estimate still rejects).
- **Names.** An `objective_values`, `chance_outcomes` or `monitor_outcomes` entry whose name the module does not
  declare (a promotion monitor for the last) is refused: readiness issue `unknown_evidence_name`, path
  `<section>.<name>`. On the library path the call is refused.
- **Every supplied outcome is validated in both bundles.** A chance outcome and a promotion-monitor outcome of the
  incumbent are checked like the candidate's (same codes), on the command line and in the library. Only the duty to
  supply monitor and chance evidence stays with the candidate: an incumbent bundle without an outcome for a chance
  constraint (or a monitor) is accepted, on the command line and in the library. A present but empty outcome
  (`harm: {}`) is malformed: `contradictory_counts` in the library, a schema error on the command line, never
  `zero_trials`. An absent candidate outcome stays missing evidence, and a candidate `trials: 0` (or no `trials` key, in the
  library) stays `zero_trials`. An evidence section that is not a mapping is refused (`malformed_evidence_section`).
- **One closed shape per kind, for every supplied outcome.** The library and the command line use the same shape for
  every supplied outcome in both bundles. A chance outcome is exactly `violations` and `trials` (counts; `trials: null`
  and any other key are malformed; the incumbent's `trials` is stated and at least 1). A monitor outcome of a
  `zero_tolerance` or `rate_bound` requirement is `n`, `k`, `u`, `pl` and a boolean `complete` (required for zero
  tolerance), and of an `aggregate_bound` requirement exactly `n`, `sum` and `complete`; a key outside the shape is
  malformed.
- **Exact arithmetic.** A decision never rests on a float subtraction or a float square. The gate reads each number as the
  decimal it is written as (`0.1` is 1/10) and forms every margin numerator, residual, variance and band bound exactly
  from those decimals; a statistic is converted to a float once, last, with a scale that cannot underflow or overflow.
  So a mean exactly at a margin or on a band edge is a tie in every form (summary, samples, paired, band), a finite
  `std` is never refused because its square is large, and `tvl-measure-validate` reads a band edge and the mean as the
  gate does. A chance constraint passes its confidence to the quantile function as it is, not as `1 - (1 - confidence)`.
- **A band's alpha** is greater than 0 and below 0.5: the TOST pass rule `max(p1, p2) < alpha` has no meaning from 0.5 on
  (a mean on an edge has p = 0.5 there), and the `1 - 2 alpha` confidence level must be positive. The schema, the lint
  (`invalid_band_alpha`) and the library refuse any other value, the policy alpha standing in when a band gives none.
- **Counts are never defaulted, and may not contradict each other.** A `chance_outcomes` entry gives `violations` and
  `trials`; `violations` above `trials` is malformed evidence, readiness issue `contradictory_counts`, path
  `chance_outcomes.<name>`, never a decision. A chance outcome without `violations` is refused, never read as zero
  (the library raises `SchemaError`). A count-form `monitor_outcomes` entry gives `n`, `k`, `u` and `pl` (all
  required; `u` and `pl` no longer default to 0), and a boolean `complete` for a zero-tolerance requirement; `k` above
  `n` is `missing_monitor_counts` as before. `u` and `pl` count units outside `n`, so no bound ties them to `n`.
- One function selects and normalises the evidence of each arm for the readiness check and for the decision, on the
  library path too (`epsilon_pareto_gate`). The cross-check between samples and stated statistics is removed: the mixed
  form no longer exists. A stated statistic is never compared with a sample statistic.
- Library `precomputed` p-values are accepted only through an explicit separate argument of the library function, never
  inside an entry. The CLI never passes it. (If no caller but tests uses it, the argument is removed.)
- **One sample.** An arm with exactly one sample has no variance. A standard (directional) objective is `inconclusive`,
  so the decision is `NoDecision`. A banded objective cannot pass (`inconclusive`); a point estimate outside the band
  is still `out_of_band` and `Reject` (`G` §3.4).

Valid and invalid example:

```yaml
# valid
objective_values:
  accuracy: { mean: 0.91, std: 0.04, n: 50 }
```

```yaml
# invalid: both forms in one entry -> schema error at objective_values.accuracy, exit 2
objective_values:
  accuracy: { samples: [0.91, 0.90], mean: 0.91, std: 0.04, n: 50 }
```

Readiness example (invalid, step 4): incumbent `accuracy: {samples: [...]}` and candidate `accuracy: {mean, std, n}`
gives `mixed_evidence_form`.

### 2.5 Minimum samples on an organisation floor

**Before.** A module monitor matched with a pack floor could raise `min_samples`, because larger counts count as
tighter (`R3` §9.2). A very large value meant the monitor reported `insufficient` and never `BREACHED`.

**Now.** On a monitor matched by a pack floor, `min_samples` must equal the floor's value after defaults. This holds for
the module, for later overlays and for later packs. Omitting `min_samples` inherits the floor's value. A different value
is the composition error `floor_min_samples_mismatch`; its message names the field and both declarations (module or
pack, and monitor name). `max_unresolved_fraction` is fixed the same way (below). `tvl-compose` and `tvl-compile-runtime` exit non-zero as for other composition errors.
The same holds for a raw meet (`tvl-compose --meet`) when either operand is an organisation pack, or when a pack given to
the command declares a floor that one of the operands carries: a floor-matched monitor must have the floor's
`min_samples` or omit it, otherwise the meet is `floor_min_samples_mismatch`, so no sequence of composition, overlay
and meet steps, each given the packs, can turn the floor's `BREACHED` into `UNKNOWN(insufficient)`. A meet of two plain
contracts without any floor keeps taking the larger value. `min_samples` of a monitor that no floor matches keeps its existing rule (`R3` §9.2: it may only grow in
an overlay).

In a meet the floor is decided by which operand owns it, never by operand order: a side that wrote no `min_samples`
inherits the other side's value, two written values must be equal, and `meet(a, b)` and `meet(b, a)` give the same
result or the same error. The decision content of the result (every value other than a name, and the order of entries) is
independent of the operand order; the pack name and the monitor and requirement names of the result come from the first
operand. There is no canonical naming. A floor-only monitor met with an agent monitor of the same name is an agent
monitor that the floor still binds.

**The order of a meet.** The result of a meet writes its `requirements`, its `monitors`, its `responses` and the `rules`
of each response in one canonical order, which is read from what each entry says and never from its name: requirements
by their identity (RFC 0003 §9.4; an obligation by the identity of the monitor it watches) and then their content,
monitors by whether they bind an agent or a floor, then their effective key and their content, responses by their rules
with each monitor named by its key, and rules by `id`. Entries equal in all of these are ordered by name. Renaming the
entries of `meet(a, b)` and of `meet(b, a)` by position therefore gives the same document, list by list. Overlays and
pack composition keep the order of their inputs.

**`blocks_promotion` in a meet.** A requirement that is met blocks promotion when either operand's requirement does:
an absent `blocks_promotion` counts as `true` (RFC 0013 §2.2(3)), so the result is `false` only when both operands
write `false`, `true` when either writes `true`, and absent when each writes `false` or nothing and at least one writes
nothing. `meet(a, b)` and `meet(b, a)` agree.

**`blocks_promotion` in an overlay or a pack composition.** Neither may stop a requirement blocking promotion: writing
`false` over a requirement that writes `true` or nothing is `runtime_overlay_weakens` in an overlay and
`requirement_weaker_than_floor` in a pack composition. Writing `true`, or omitting the key, over `false` is allowed.

**An omitted `min_samples` stays omitted.** A monitor that no operand gave a `min_samples` is written without one
by a meet, an overlay or a pack composition that does not match it to a floor; the role default is read where the
monitor is compiled or checked, and it never turns the omission into a written value that a later floor must equal.
A monitor a floor is matched to is written with the floor's value. So `tvl-compose A --pack F --meet B` composes when
`A` and `B` omit the value that `F` supplies, and a module that composes with a pack compiles with it
(`tvl-compile-runtime` composes the packs into a module that is well formed before it checks the values the packs
supply, so a monitor that omits a required `min_samples` that a matched floor supplies compiles to the contract of the
composed file; one no floor supplies is still `runtime_invalid_profile`).

**A second monitor of a requirement.** A pack monitor that pairs with no monitor of the result (a burn monitor beside the
primary one) is attached to the requirement of the result that has the same identity and is already watched by a monitor,
whatever that requirement is called, and that requirement is held to the floor's bound; only a requirement of another
identity under the same name is `runtime_name_collision`.

**What the module wrote stays.** `tvl-compile-runtime` compiles every rule that the module itself wrote, whatever monitor
it watches, a monitor of a floor included; it leaves out only the rules that a given pack declares (a rule of the same
`id` in a response of the same name), which belong to that pack's own contract. A meet of two packs on the command
line is a pack that holds both (the tighter value of each); it is not composed with a pack again, and a pack given with
`--pack` to such a meet is refused as `runtime_invalid_profile`.

**What a meet is defined for.** A raw meet of two modules is defined only for the runtime sections: `requirements`,
`monitors` and `responses`. Every other section (`tvars`, `cvars`, `policies`, `composites`, `constraints`,
`objectives`, `promotion_policy`, `exploration`, `environment`, `evaluation_set`, `realizations`, and `tvl` except
`tvl.module`) must be equal in both operands as canonical data, an absent section being unequal to a present one.
Otherwise the command refuses with `meet_incompatible_sections`; its message names the sections that differ and both
operands, and says to use an overlay, because an overlay is the tool that changes those sections and checks that it only
narrows them. No section is dropped, and none is taken from one operand without the other agreeing. The module name comes
from the first operand, as the names of §2.5 do; the declared `tvl_version` of the result is the newest one that either operand states, whichever operand states it (a
module that states none meets one that states 1.9 in a result that states 1.9, in both orders), so that a construct of
either operand stays readable. A meet of a module and a pack, or of two packs, has no other sections
to compare.

**Every pack given to a command holds in its result.** The result of a command is checked against every pack given to
it, by the same function that composes a pack into a module: the pack is composed into the result, which either satisfies
it (and is returned unchanged by that step) or is refused with the pack's own code (`requirement_weaker_than_floor`,
`floor_min_samples_mismatch`). A pack monitor is matched by its effective floor key (RFC 0003 §9.4), never by a name,
and it is held against every module monitor of that key: a floor-only monitor carried from an earlier step and an
agent monitor of the same key are both checked. In `tvl-compose --meet` the operands are met first and the packs are
composed into the meet, so that a pack applied to one operand cannot make the meet depend on the operand order; a pack
that is itself an operand of the meet is checked in the same way. `tvl-compile-runtime` composes each pack into the
module in order (§2.8). A step that is given no pack enforces no floor (see below).

**A pack requirement that nothing observes.** A pack requirement that no monitor of the pack names could not be enforced:
there is no monitor whose verdict would show it breached. `lint_pack` reports it as the error
`pack_requirement_unmonitored`, and every command that reads a pack refuses it with that code, so that composition never
drops it silently. A pack that declares a requirement declares the monitor that observes it. Several monitors of one pack
may observe one requirement (a primary and a burn monitor); the requirement is carried once.

**Numbers are exact.** No number passes through binary64 in composition. An integer stays an integer (a bound of
9007199254740993 is not 9007199254740992.0), a number read from a file is written back with a text that reads as the same
exact value (a decimal that binary64 cannot hold is written as its exact decimal, and as a significand with an exponent
when the fixed spelling would hold more digits than the reader accepts, so that every number written can be read again as
the same exact value), and every comparison of bounds, bands,
thresholds, ranges and budgets, in the pack composition, in the meet and in the overlay checks of `tvl-compose`, compares
exact rationals read by the one exact reader. A composed file read again gives exactly the values of its source. A
constraint clause kept or restated by an overlay is identified by the structure of its parsed formula, never by its text:
`n = 1 => n = 2 => n = 3` is `n = 1 => (n = 2 => n = 3)`, and `{when: "n = 1 => n = 2", then: "n = 3"}` is the other
formula, `(n = 1 => n = 2) => n = 3`.

**Where the floor lives.** A floor is enforced against the packs given to the command that runs. A module file carries
no floor record, and none is written into it: whoever can edit the module can edit a record in it, so a record there
would give false assurance. Every command that reads a module and packs (`tvl-compose` in its plain, overlay and `--meet`
forms, and `tvl-compile-runtime`) takes one order: it reads and validates the packs first, rebuilds the floor records
from them for the floor-only monitors that the files carry, then lints and composes the files with those records. No
command lints a carried floor-only monitor before the packs that vouch for it are known. A floor-only monitor that no
given pack declares is `tenant_floor_outside_pack`. Composing an output file again with the same packs succeeds and
changes nothing, and the contract compiled from it with the packs is the contract compiled from the source with the
packs. The same file with a raised `min_samples` is `floor_min_samples_mismatch` (a changed `max_unresolved_fraction` is `floor_max_unresolved_fraction_mismatch`); with a looser limit it is
`requirement_weaker_than_floor`. The last step before `tvl-compile-runtime` or the promotion gate must be given the
packs. A step that is given no pack (a plain meet of two files) enforces only the floors that its operands are
declared with, and refuses a carried floor-only monitor as `tenant_floor_outside_pack`; a file that has been through such
a step has no floor guarantee until a step with the packs runs again.

```yaml
# pack floor
- { name: floor_m, requirement: r, phase: runtime, applies_to: tenant_floor, evidence: { source: customer_side },
    decision: { method: clopper_pearson_rational_v2, confidence: 0.95, min_samples: 200 } }
```

A module monitor of the same key with `min_samples: 200`, or with none, is valid. With `min_samples: 5000` it is
`floor_min_samples_mismatch`.

**`max_unresolved_fraction` is fixed by the floor in the same way.** A window with more
unresolved units than the fraction tolerates may be answered `UNKNOWN(unresolved)` (Definition 12.13), so a fraction lower
than the floor's could hide a breach that the floor's own monitor reports. How an evaluator profile counts those units,
and in which order it applies its rules, is the profile's. On a monitor matched by a floor, `max_unresolved_fraction` is therefore
treated exactly as `min_samples` is, by the same function: it must equal the floor's value after defaults (compared as
exact numbers, so 0.05 and 0.050 are equal) or be omitted, in which case it inherits the floor's value, also where the
role default would differ; an omitted one stays omitted until packs are applied; the same holds in overlays, later
packs, a meet with a pack on either side, `tvl-compile-runtime` and a recomposed output. A different value, higher or
lower, is the composition error `floor_max_unresolved_fraction_mismatch`, with the message form and path of
`floor_min_samples_mismatch`. A monitor that no floor matches keeps the tightening rule (the value may only go down). A
pack has no promotion monitors (RFC 0003 T16), so the promotion default of 0 never meets a floor.

```yaml
# pack floor
- { name: floor_m, requirement: r, phase: runtime, applies_to: tenant_floor, evidence: { source: customer_side },
    decision: { method: clopper_pearson_rational_v2, confidence: 0.95, min_samples: 200, max_unresolved_fraction: 0.05 } }
```

A module monitor of the same key with `max_unresolved_fraction: 0.05` (or `0.050`), or with none, is valid. With `0` or
`0.1` it is `floor_max_unresolved_fraction_mismatch`.

### 2.6 Chance constraints and calibration evidence (clarification of RFC 0001 §3.6)

`R1` §3.6 stays: a non-empty `promotion_policy.chance_constraints` makes the module strict, and the ban on a fallback
winner stays. Clarification: the gate asks for calibration evidence for every CVAR the module declares, as it does today. It
does not check whether the candidate consumes the CVAR, so a candidate that does not consume a declared CVAR can be
refused for want of a certificate it does not need. A module with chance constraints and no CVAR and no composite with a
calibrated member has nothing to certify, needs no certificate, and gets a decision (`G` §1).

### 2.7 Constraint text

One parser serves the solver and the configuration checks. The grammar (`tvl.ebnf`) and the formal semantics (`S` §2.6)
describe what it accepts.

**Before.** The parser accepted `==`, `True`, `False` and any unquoted word. It refused chained `=>` and exponent
literals, although the grammar allows them.

**Now.**

| Input | Result | Code | Exit |
|-------|--------|------|------|
| `a => b => c` | accepted; right-associative: `a => (b => c)` | none | 0 |
| `model == large` | parse error; message says: use `=` instead of `==` | `invalid_structural_expression` | non-zero (`tvl-config-validate` and the other tools) |
| `flag = True`, `flag = False` | parse error; message says: use `true` / `false` | `invalid_structural_expression` | same |
| `temperature < 1e-3`, `x >= 2.5e2` | accepted within the limits below | none | 0 |
| a literal with more than 40 significant digits, or a normalised exponent with absolute value above 308 (see Numbers) | parse error | `invalid_structural_expression` | same |
| `model = large` where `large` is a member of `model`'s domain and not a declared variable | accepted: `large` is the string | none | 0 |
| `a = b` where `b` is a declared variable | accepted: variable equality | none | 0 |
| a bare word that is a declared variable **and** a member of the left variable's domain | error | `ambiguous_bare_word` | same |
| a bare word that is neither a declared variable nor a member of the left variable's domain | error | `unknown_bare_word` | same |
| `n > 1.5` with `n` an `int` variable | type error (rule T-Cmp of `S` §4.6); unchanged | `constraint_type_mismatch` | same |
| `m = 1` with `m` an `enum[str]`, or a tuple of the wrong length | type error | `constraint_type_mismatch` | same |

- **Bare words.** A bare word is an identifier written without quotes where a value is expected: on the right of `=`
  and `!=`, and inside `{ ... }` after `in`. It names a declared variable if there is one, else it is a string. It must
  not be `true`, `false`, `and`, `or`, `not` or `in`. The two guards are: error when it is both a declared variable and a
  member of the left variable's domain (`ambiguous_bare_word`); error when it is neither (`unknown_bare_word`). So adding
  a variable, or a typo, can never silently change what a constraint means. Quoting a word (`'large'`) is always allowed
  and always means a string. Bare words are allowed because authors write them; quoting is the safer form.
- **Numbers.** `-?[0-9]+(\.[0-9]+)?(e[+-]?[0-9]+)?`. Significant digits are the digits of the mantissa after leading
  zeros are dropped; trailing zeros count. At most 40. The exponent `e` is lowercase in constraint text. The one exponent rule: the
  normalised value (`d.ddd x 10^e`) has `|e| <= 308`. It is not a limit on the written exponent: `0.1e+309` is
  `1e308` normalised and is accepted, while `1e309` and `0.` followed by 4,999 zeros and a `1` are refused. The same
  bound applies wherever a number is read exactly (constraints, domains, derived constraints). In a YAML document a plain
  scalar of the form `-?[0-9]+(\.[0-9]+)?[eE][+-]?[0-9]+` loads as a number (`1e-3` is 0.001, as `1E3` is 1000); a quoted
  one is text. Zero must be written as zero: a literal whose digits are all zero has at most 40 digits.
  A number is never approximated: it is read exactly or refused. The spellings `+1`, `1.` and `1e` are not numbers.
- **Spelling follows the grammar.** `in` takes a brace set with at least one value (`n in {1}`; not `[1]`, not `{}`);
  `<`, `<=`, `>` and `>=` take a number on the right (an interval is `number op variable op number`); a tuple has at least
  one value; a single `not` precedes an atom or a parenthesised formula (`not (not a = 1)`, not `not not a = 1`). A quoted
  token is always a string, in every tool.
- **One type check.** The type rules of `S` §4.6 run over every atom of a constraint, in one module
  (`tvl.constraint_typing`) that the linter, the structural solver and the configuration validator all call, before the
  solver and before a configuration is evaluated. A type error has one code, `constraint_type_mismatch`, in every tool.
  An undeclared variable is `undeclared_tvar` in every tool.
- **Order of classes.** A formula is refused for the first class found, in this order: parse error, bare word, type
  error, domain; every issue of that class is listed. A value outside the declared domain
  (`constraint_value_out_of_domain`) is an error of the linter only; the solver and the configuration check evaluate it.
- **A number is typed by its value.** `2.0` and `1e1` are integers and `1.5` is not, so `n = 2.0` is well typed for an
  `int` variable and `n = 1.5` is not.
- **Interval bounds are typed like comparison bounds.** A fractional bound on an `int` variable is a type error, and so
  is a lower bound above the upper bound. A strict bound (`0 < n <= 2`) on an `int` is valid.
- **A set lists values.** A bare word in `{ ... }` that names a declared variable is an error: `ambiguous_bare_word` if
  it is also a member of the left variable's domain, else `unknown_bare_word`. `True` and `False` are always parse errors
  when unquoted; `TRUE` is an ordinary bare word.
- **Zero obeys the exponent limit.** `0e999` is refused like any other literal; the number limits also apply to the
  `env.context` values read by derived constraints.
- **Spacing and escapes.** Spaces, tabs and newlines separate tokens, and a keyword or a word must be separated from a
  number (`1or` is refused). In a quoted string a backslash makes the next character literal: there are no control
  escapes, so `\n` is the letter `n`.
- **Tuples.** Tuple variables compare only when their component types are equal, and an `enum[T]` component differs from
  a `T` component: `tuple[enum[str], int]` and `tuple[str, int]` do not compare. A tuple value must have the arity of the
  variable's tuple.
- **Derived constraints are exact.** A derived constraint is `affine_term { (+|-) affine_term } op number`, read by the
  grammar of `tvl.ebnf` (a coefficient comes before `*`; no parentheses, unary signs, `==`, or comments) and evaluated
  over exact rationals: a number is read exactly from its text, an integer context value is exact, and a float context
  value is read from its shortest round-trip decimal text (the YAML reader keeps only the binary64 value, so the source
  text is not available), so `0.1 + 0.2 = 0.3` holds.
- Messages never repeat the constraint text beyond the offending token.

### 2.8 Pack order

**Before.** `tvl-compose` dropped floor-only monitors between packs, and `tvl-compile-runtime` kept them. The same packs
could compose in one tool and fail in the other.

**Now.** The command-line order of `R3` §9.4 stays: each pack is composed against the result so far, and the result so
far is the candidate. Floor-only monitors stay in the accumulated result between packs, in both tools. `tvl-compose`
keeps them in its output, so that a later step given the same packs (another pack, an overlay, a meet) still sees them;
`tvl-compile-runtime` filters them from the module's contract at the end, since floor-only monitors are
compiled from the pack's own contract. Both tools give the same answer (accepted or refused, and the same code) for
the same packs in the same order. The output of `tvl-compose --pack` is a module file; it carries no record of its
floors (§2.5), so a later command is given the same packs again.

Effect: with pack `a` (floor `max_rate: 0.05`) and pack `b` (floor `max_rate: 0.10`) on one monitor key and no module
monitor, `--pack a --pack b` composes: the accumulated 5% monitor is tighter than the 10% floor, so the effective limit is
5%. `--pack b --pack a` fails with `requirement_weaker_than_floor`: the accumulated 10% monitor is weaker than the 5%
floor. The error names the field (`max_rate`) and both declarations (pack `b` monitor `m`, pack `a` monitor `m`). Put the
stricter pack first.

### 2.9 Version

The language version is 1.9. The rules of this RFC apply to every accepted `tvl_version`; there is no behaviour that
depends on the declared version below 1.9, and every rule that is keyed to exactly 1.8 holds for 1.9 as well. Documents
that declare 1.9 are accepted by tools that implement this RFC. The declared-version tables and pages list 1.8 and 1.9.

The known-version check is the first check of every command and of the library compiler (`compile_runtime_document`), before
the draft-construct check and before any construct of the document is read. Every explicitly declared `tvl_version` must be a known version: 1.0 to 1.9 (1.6 is known: a 1.6 document is read with the
constructs of 1.5, `R11` §3). Anything else is `unknown_tvl_version`, in every command and library function that loads a
module or a pack, and it is the first finding: before the schema, the syntax checks and the construct minima, so a pack
or a runtime module that declares `99.0` gets `unknown_tvl_version` and never `declared_version_below_constructs`. A
document that declares no version stays valid where it was valid before. `environment.snapshot_id` and the schedule
anchor are read by one RFC 3339 reader: second 60 is valid only at 23:59 UTC after the offset is applied, and denotes the
instant after 23:59:59, so it compares as that instant.

### 2.10 Related corrections

- A boolean domain keeps exactly its declared values in the solver, the configuration validator and the encoder: a domain
  `[true]` does not accept `false`.
- A boolean is not a number in `encode` either (the rule of `S` §2.3 and §4.3 that the validator already follows).

## 3. Compatibility

There are no users that depend on the old behaviour, so this RFC keeps no alias, shim or dual path. The breaks are:

| # | Break | Before | Now |
|---|-------|--------|-----|
| B1 | gate arguments | `--policy` and the two-file form worked; `--config` absent | `--config` required; the others removed; usage error, exit 2 |
| B2 | candidate validity | not checked | `invalid_configuration`, exit 2 |
| B3 | configuration digest | none | missing or different: `invalid_configuration`, exit 2 |
| B4 | evidence identity | not checked | `evidence_mismatch`, exit 2 |
| B5 | objective entry | any extra keys; `p_value`, `delta` read | closed; schema error |
| B6 | both forms in one entry | cross-checked | schema error; arms in different forms: `mixed_evidence_form` |
| B7 | summary `n` | integer >= 1 | integer >= 2 |
| B8 | `paired: true` without usable samples | Welch's test | `paired_evidence_invalid` |
| B9 | deprecated `objectives`, `chance`, `summary` in a bundle; related warnings | accepted | schema error |
| B10 | `min_samples` on a floor | any value >= the floor | must equal the floor: `floor_min_samples_mismatch` |
| B10b | `max_unresolved_fraction` on a floor | any value <= the floor | must equal the floor: `floor_max_unresolved_fraction_mismatch` |
| B11 | `==`, `True`, `False` | accepted | parse error |
| B12 | bare words | accepted without check | guarded: `ambiguous_bare_word`, `unknown_bare_word` |
| B13 | literals over 40 digits or a normalised exponent above 308 | accepted or refused inconsistently | `invalid_structural_expression` |
| B14 | pack order | `tvl-compose` and `tvl-compile-runtime` could differ | same answer |

Accepted without a break: chained `=>` and exponent literals within the limits (they were refused; the grammar allowed
them). Documents of earlier versions are read under these rules; a module that was valid stays valid unless B10, B11,
B12 or B13 applies to it.

## 4. Semantics and proofs

`S` §9.7 Definition 9.11 states the order of §2.1 and adds Definition 9.11a (Evidence binding). `S` §10.5 lists the
obligations of a gate. `S` §2.6 states the constraint literals of §2.7. No theorem of `S` §12 changes. Lean files are not
changed by this RFC: `Valid` and the statistics of 9.4 are unchanged; the new steps are checks that run before them.

## 5. Conformance

All cases use the module, configuration and bundles below. A case changes only what it names. Each expected output lists
the process exit code, the top-level `code` (or `decision`) and, where named, the issue codes and paths. Cases are
`conformance/cases/promotion-gate/*.yml` (P-cases) and `conformance/cases/constraints/*.yml` (K-cases). The F-cases are
runtime composition cases: F01 and F02 are `conformance/cases/runtime/composition/floor-min-samples-*.yml`; F03 to F06 need
a chain of packs or of files, which that case format cannot carry, so they are pytest tests
(`tests/test_rfc0015_composition.py`); the cross-command grid (modules with matched and unmatched floors, one, two and
repeated packs, the five command sequences, and six tamperings of the written file) is
`tests/test_rfc0015_floor_grid.py`.

Module `module.tvl.yml`:

```yaml
tvl:
  module: demo.gate
tvl_version: "1.9"
environment:
  snapshot_id: "2026-12-01T00:00:00Z"
evaluation_set:
  dataset: demo_tuning
  seed: 7
  holdout:
    dataset: demo_holdout
    seed: 11
    digest: "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
tvars:
  - name: model
    type: enum[str]
    domain: [small, large]
  - name: retries
    type: int
    domain: { range: [0, 5] }
constraints:
  structural:
    - expr: "model = large => retries <= 2"
objectives:
  - name: accuracy
    direction: maximize
promotion_policy:
  dominance: epsilon_pareto
  alpha: 0.05
  min_effect:
    accuracy: 0.01
```

Configuration `candidate.config.yml` (digest `d10b629ce0cab8ef72077030f555b1fce3852009932c1e8ff40446bb9b6edd2b`):

```yaml
config_id: demo.default
module_id: demo.gate
assignments:
  model: small
  retries: 3
```

Incumbent `incumbent.bundle.yml`:

```yaml
bundle_id: demo.incumbent
module_id: demo.gate
evaluation:
  dataset: demo_holdout
  seed: 11
  digest: "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  snapshot_id: "2026-12-01T00:00:00Z"
objective_values:
  accuracy: { mean: 0.80, std: 0.05, n: 50 }
```

Candidate `candidate.bundle.yml` is the incumbent with `bundle_id: demo.candidate`, the key
`config_digest: "d10b629ce0cab8ef72077030f555b1fce3852009932c1e8ff40446bb9b6edd2b"` added under `evaluation`, and
`accuracy: { mean: 0.90, std: 0.05, n: 50 }`.

Command: `tvl-ci-gate module.tvl.yml incumbent.bundle.yml candidate.bundle.yml --config candidate.config.yml --json`.

| Case | Change from the base files | Expected |
|------|---------------------------|----------|
| P01 base | none | exit 0, `decision: "Promote"` |
| P02 no `--config` | omit `--config` | exit 2, usage error, no `decision`, no `code` |
| P03 `--policy` | add `--policy p.yml`, drop the module | exit 2, usage error, no `decision` |
| P04 broken constraint | config `model: large`, `retries: 3`; candidate `config_digest` of that config (`3d9b06d54c78053459f4419938f2e697960fe5454ebf9476bb0d30c06c6018ce`) | exit 2, `code: invalid_configuration`, no `decision`; one issue `constraint_failed`, `constraint_index: 0` |
| P05 out of domain | config `retries: 9` (and matching digest) | exit 2, `invalid_configuration`; issue `domain_violation`, `path: retries` |
| P06 missing assignment | config without `retries` | exit 2, `invalid_configuration`; issue `missing_assignment`, `path: retries` |
| P07 unknown assignment | config adds `extra: 1` | exit 2, `invalid_configuration`; issue `unknown_assignment` |
| P08 wrong module | config `module_id: other.module` | exit 2, `invalid_configuration`; issue `module_mismatch` |
| P09 unsatisfiable module | module adds the second structural clause `expr: "retries > 9"` (no setting satisfies the module), config of the base | exit 2, `invalid_configuration`; issue `constraint_failed`, `constraint_index: 1`; the gate makes no solver call |
| P10 unevaluable check | module domain of `model` replaced by `{registry: unresolved_registry}`, which cannot be resolved offline | exit 2, `invalid_configuration`; issue `configuration_unevaluable` |
| P11 digest missing | remove `config_digest` from the candidate bundle | exit 2, `invalid_configuration`; issue `config_digest_missing`, `path: candidate.evaluation.config_digest` |
| P12 digest different | `config_digest` of `retries: 4` | exit 2, `invalid_configuration`; issue `config_digest_mismatch`, same path |
| P13 digest form | `config_digest: "sha256:..."` | exit 2, schema error at `evaluation.config_digest`, no `code` |
| P14 wrong dataset | incumbent `evaluation.dataset: demo_tuning` | exit 2, `code: evidence_mismatch`; issue path `incumbent.evaluation.dataset` |
| P15 wrong seed | candidate `evaluation.seed: 12` | exit 2, `evidence_mismatch`; path `candidate.evaluation.seed` |
| P16 missing digest | candidate without `evaluation.digest` | exit 2, `evidence_mismatch`; path `candidate.evaluation.digest` |
| P17 wrong snapshot | incumbent `snapshot_id: "2026-12-02T00:00:00Z"` | exit 2, `evidence_mismatch`; path `incumbent.evaluation.snapshot_id` |
| P18 no block on incumbent | delete `evaluation` from the incumbent | exit 2, `evidence_mismatch`; issues for `dataset`, `seed`, `digest`, `snapshot_id` |
| P19 no block on candidate | delete `evaluation` from the candidate | exit 2, `code: invalid_configuration`; issue `config_digest_missing` (step 2 wins over step 3) |
| P20 both failures | P04 and P14 together | exit 2, `invalid_configuration` (step 2 wins over step 3) |
| P21 identity and form | P14 and incumbent `accuracy` as `samples` while candidate is summary | exit 2, `evidence_mismatch` (step 3 wins over step 4); no `readiness_issues` |
| P22 unpinned seed | module without `holdout.seed`; candidate `seed: 99` | exit 0, `Promote` (an unpinned key is not compared) |
| P23 no holdout | module without `holdout`; both bundles `dataset: demo_tuning`, `seed: 7`, no `digest` | exit 0, `Promote` |
| P24 extra key | candidate `accuracy: {mean: 0.9, std: 0.05, n: 50, p_value: 0.0}` | exit 2, schema error at `objective_values.accuracy`; no `code` |
| P25 `delta` key | same with `delta: 1.0` | exit 2, schema error |
| P26 both forms | candidate `accuracy: {samples: [0.9, 0.91], mean: 0.9, std: 0.05, n: 50}` | exit 2, schema error; no `code` |
| P27 `n` = 1 | candidate `accuracy: {mean: 0.9, std: 0.05, n: 1}` | exit 2, schema error at `objective_values.accuracy.n` |
| P28 missing `std` | candidate `accuracy: {mean: 0.9, n: 50}` | exit 2, schema error |
| P29 non-finite | candidate `accuracy: {samples: [.nan, 0.9]}` | exit 2, schema error |
| P30 mixed arms | incumbent `accuracy: {samples: [0.78, 0.80, 0.82]}`, candidate summary | exit 2, `readiness_issues` contains `mixed_evidence_form`, path `accuracy`; no `decision` |
| P31 paired without samples | candidate `accuracy: {mean: 0.9, std: 0.05, n: 50, paired: true}` | exit 2, schema error (`paired` needs `samples`) |
| P32 paired, unequal | both arms samples, 10 and 9 values, candidate `paired: true` | exit 2, `readiness_issues` contains `paired_evidence_invalid`, path `accuracy` |
| P33 paired, equal | both arms 10 samples, candidate `paired: true`, candidate clearly better | exit 0, `Promote`; `test_type: "paired"` |
| P34 single sample | both arms `samples` of one value each | exit 2, `decision: "NoDecision"` |
| P35 band, one sample, outside | banded objective, candidate `samples: [120]`, band `[95, 105]` | exit 2, `decision: "Reject"` |
| P36 band, one sample, inside | same with `samples: [100]` | exit 2, `decision: "NoDecision"` (a band cannot pass) |
| P37 chance only | module with a chance constraint and no CVAR, `chance_outcomes` passing | exit 0, `Promote`; no `calibration_evidence_unsupported` |
| P38 CVAR | module declares a CVAR | exit 2, readiness issue `calibration_evidence_unsupported` |
| P39 library path | `epsilon_pareto_gate` called with a candidate entry that has `p_value` or has both forms | the call is rejected before any statistic and returns no decision; the `p_value` is never used |
| P40 valid candidate, poor evidence | candidate `mean: 0.80` | exit 2, `decision: "NoDecision"` (a valid candidate is not promoted without dominance) |
| P41 band mixed form | banded objective, incumbent `samples`, candidate summary | exit 2, readiness `mixed_evidence_form`, path `length` |
| P42 band paired unequal | banded objective, candidate `paired: true`, 3 and 2 samples | exit 2, readiness `paired_evidence_invalid` |
| P43 library band missing | library call, banded objective absent from the incumbent | `NoDecision`, never `Promote`; with the incumbent present, `Promote` |
| P44 CLI band missing | same, command line | exit 2, readiness `missing_statistical_evidence` |
| P45 library chance, no violations | `chance_outcomes: {harm_rate: {trials: 100}}` | the call is refused, issue `contradictory_counts` |
| P46 CLI chance, no violations | same, command line | exit 2, schema error at `chance_outcomes.harm_rate` |
| P47 violations above trials | `violations: 101, trials: 100` | exit 2, readiness `contradictory_counts`, no decision |
| P48 library violations above trials | same, library | the call is refused, issue `contradictory_counts` |
| P49 unknown objective | `objective_values.extra_metric` not declared | exit 2, readiness `unknown_evidence_name`, path `objective_values.extra_metric` |
| P50 unknown chance | `chance_outcomes.other` not declared | exit 2, readiness `unknown_evidence_name` |
| P51 library unknown name | same as P49, library | the call is refused, issue `unknown_evidence_name` |
| P52 old version | module `tvl_version: "1.2"` with `monitors` and `requirements` | exit 2, lint `declared_version_below_constructs`, no decision |
| P53 library, incumbent counts | incumbent `violations: 11, trials: 10` | the call is refused, issue `contradictory_counts` |
| P54 CLI, incumbent counts | same, command line | exit 2, readiness `contradictory_counts` |
| P55 library, empty outcome | `harm_rate: {}` in either bundle; `trials: 0` | refused (`contradictory_counts`); `trials: 0` is the `Error` decision |
| P56 CLI, empty outcome | candidate `harm_rate: {}` | exit 2, schema error at `chance_outcomes.harm_rate` |
| P57 no module_id | candidate bundle without `module_id` | exit 2, `evidence_mismatch` at `candidate.module_id` |
| P58 other module_id | incumbent `module_id: other.module` | exit 2, `evidence_mismatch` at `incumbent.module_id` |
| P59 config without module_id | configuration without `module_id` | exit 2, `invalid_configuration`, issue `module_mismatch` |
| P60 library section not a mapping | `objective_values: []`, `chance_outcomes: 0` | the call is refused, issue `malformed_evidence_section` |
| K01 chain | `a => b => c` over three boolean variables | accepted; equals `a => (b => c)` on all 8 assignments |
| K02 `==` | `model == large` | non-zero exit, `invalid_structural_expression`, message names `=` |
| K03 `True` | `flag = True` (boolean `flag`) | `invalid_structural_expression`, message names `true` |
| K04 `False` | `flag = False` | `invalid_structural_expression`, message names `false` |
| K05 exponent | `temperature < 1e-3` (float) | accepted; same as `temperature < 0.001` |
| K06 exponent limit | `x < 1e309` and `x < 1e-309` | each `invalid_structural_expression` |
| K07 digit limit | a literal of 41 significant digits | `invalid_structural_expression`; with 40 digits: accepted |
| K08 bare word, member | `model = large` | accepted; equals `model = 'large'` |
| K09 bare word, variable | `model = other` where `other` is a declared `enum[str]` variable | accepted as variable equality |
| K10 ambiguous | `model = large` where `large` is also a declared variable | `ambiguous_bare_word` |
| K11 unknown | `model = larg` | `unknown_bare_word` |
| K12 membership | `model in {small, large}` | accepted; `model in {small, tiny}` is `unknown_bare_word` |
| K13 reserved | `model = and` | parse error `invalid_structural_expression` |
| K14 fraction, int | `retries > 1.5` with `retries` an `int` | `constraint_type_mismatch`, as before |
| K15 boolean domain | a variable with domain `[true]`, assignment `false` | `domain_violation`; the solver offers only `true` |
| F01 floor equal | module monitor `min_samples` equal to the floor's, or absent | composes; effective value is the floor's |
| F02 floor different | module monitor `min_samples: 5000`, floor 200 | `floor_min_samples_mismatch`; message names `min_samples` and both declarations |
| F03 overlay | an overlay changes a floor-matched monitor's `min_samples` | `floor_min_samples_mismatch` |
| F03b fraction | a floor-matched monitor's `max_unresolved_fraction` differs from the floor's (higher, lower, in the module, an overlay, a later pack, a meet), or is omitted | `floor_max_unresolved_fraction_mismatch`; omitted inherits; cases `floor-max-unresolved-fraction-*.yml` |
| F04 later pack | pack `b` floor with `min_samples: 300` over a result carrying pack `a`'s 200 | `floor_min_samples_mismatch` |
| F05 pack order | packs `a` (`max_rate` 0.05) and `b` (0.10), floor-only | `--pack a --pack b` composes; `--pack b --pack a`: `requirement_weaker_than_floor`, field `max_rate`, both pack and monitor names; `tvl-compose` and `tvl-compile-runtime` give the same result in each order |
| F06 meet | `--meet` of a module with a pack (either order), or of a composed file with a raised copy of itself given the same pack | `floor_min_samples_mismatch`; a meet of two plain contracts keeps the larger value; `meet(a, b)` and `meet(b, a)` differ only in names, which come from the first operand |
| F07 meet and pack | `tvl-compose A --pack F --meet B` where `B` has a monitor of the floor's key with a different name and a looser limit | `requirement_weaker_than_floor`; with a stricter limit the result holds both packs' floor, the result composed again with `F` is unchanged, and `A` and `B` swapped give the same content |
| F08 meet sections | `--meet` of two modules that differ in `constraints`, `objectives` or another section outside the runtime sections | `meet_incompatible_sections`, naming the sections and both operands; equal sections meet, taking the newest explicit `tvl_version` of either operand and the first operand's module name |
| F09 unmonitored | a pack requirement that no pack monitor names, in `lint_pack`, `tvl-compose` (plain and `--meet`) and `tvl-compile-runtime` | `pack_requirement_unmonitored` |
| F10 retention | an overlay replaces `{when: "n = 1 => n = 2", then: "n = 3"}` by `n = 1 => n = 2 => n = 3` (and the reverse) | refused as a dropped clause; `{when: A, then: B}` and `A => B` are one clause |
| F11 exact numbers | an aggregate bound of 9007199254740993 in a pack and in a module; a float domain value of 0.100000000000000001 | the written file holds the same exact values and composes again with the same pack |

## 6. Alternatives considered

1. **Run a solver on the module and decide validity from satisfiability.** Rejected: a valid candidate is already a
   witness. A solver call adds a dependency and no information.
2. **Keep the policy-only two-file form.** Rejected: without the full module it cannot answer `Valid`.
3. **Make the evidence block optional and warn.** Rejected: a missing block would be a silent pass. Required, and
   honest about being a declaration.
4. **Keep the cross-check between samples and stated statistics.** Rejected: the mixed form no longer exists, so
   there is nothing to cross-check. The old rule needed a long tolerance paragraph.
5. **Reject unquoted words.** Considered because the same typo can then never become a string. The owner chose to allow
   them; the two guards remove the silent cases.
6. **Evaluate an integer against a fraction exactly (`n > 1.5` as `n >= 2`).** Rejected. Rule T-Cmp types the literal
   and the variable alike; the guide is corrected, not the rule.
7. **Order packs by name.** Rejected: the command-line order is the author's choice and already specified.

## 7. Open questions

1. `config_digest` compares `1` and `1.0` as different. Whether a float variable should canonicalise integral values
   is not decided here.
2. Whether `evaluation.seed` should be required for modules that do not pin a seed.
3. Whether a later RFC should let a producer sign the `evaluation` block, so that it is more than a declaration.
