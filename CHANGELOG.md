# Changelog

All notable changes to the TVL spec, schema, tools, and SDK will be documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- `tvl-compose` overlays and pack compositions no longer accept `blocks_promotion: false` over a requirement that blocks promotion (`runtime_overlay_weakens` / `requirement_weaker_than_floor`).
- Composition: rules of one `id` now compose `protects` and `admit` in the tightening direction only. An overlay that drops a protected requirement or adds `admit` is refused (`runtime_overlay_weakens`), a meet protects the union and keeps `admit` only when both sides have it (a pack cannot state `admit`, so a meet with a pack keeps the module's), and different `admit.tvar` values are `runtime_incompatible_replacement`. Before, the overlay side was copied. For a pack passed unvalidated to the API (the pack schema forbids `protects`), pack `protects` names are rewritten to the matched requirement names. A meet now gives the same `protects` in either operand order when one side writes `protects: []` and the other omits it.
- A pack rule whose `protects` is not a list of requirement names is refused as `runtime_invalid_profile` at `responses/<i>/rules/<j>/protects` instead of raising a `TypeError`. The pack schema forbids `protects` on pack rules, so this applies only to a pack passed unvalidated to the composition API; the CLI and compiler report `schema_error` first.
- A meet of a module requirement that writes `blocks_promotion: false` with a pack requirement that blocks promotion now blocks promotion through the composition API too. The module's `false` was kept because the requirement was updated in place rather than replaced; the CLI already refused this composition with `requirement_weaker_than_floor`, and an API call with linting on raised a lint error rather than weakening.

## [2.0.0] - 2026-12-13

Breaking: the gate's `--policy` option is removed; pass `--config` (RFC 0015). Language version 1.9.

### Added

- TVL 1.8, static side of RFC 0013 (Requirements and Realizations, accepted 2026-12-07): the root `realizations` section (`RealizationDecl`, `ImplementationRef`, `RealizationExamples`), `blocks_promotion` on requirements, the `latency_ms` aggregate metric, and the `evaluation_set` keys `version`, `examples` and `holdout` (`dataset`, `seed`, `digest`, `examples`, `sealed`). A checker predicate is allowed as the `violation` of a `zero_tolerance` requirement, and a promotion-phase `aggregate_bound` monitor on `evaluation_set` with `exact_aggregate_v1` is accepted statically; their gate meaning is described below. Version-gated: a module using them must declare `tvl_version: "1.8"` (`declared_version_below_constructs` otherwise).
- New lint codes: `requirement_not_realized`, `realization_missing_implementation`, `realization_missing_checker`, `realization_checker_mismatch`, `realization_too_few_examples`, `realization_no_tuning_examples`, `realization_holdout_not_declared`, `realization_min_samples_required`, `checker_not_realized`, `realization_unknown_requirement`, `realization_duplicate`, `realization_duplicate_name`, `realization_unknown_variable`, `realization_invalid_code_ident`, `realization_invalid_checker`, `realization_examples_exceed_partition`, `realization_unexpected_examples`, `evaluation_set_dataset_not_identifier`, `runtime_zero_tolerance_checker_source`, `holdout_not_sealed`, `realization_minimum_not_computable`. The minimum number of Holdout examples for a `rate_bound` promotion monitor is computed in exact rational arithmetic.
- Realized-rule findings of a requirement with `blocks_promotion: false` have severity `info`, so `tvl-validate` reports them and does not refuse the module (it refuses on every non-`info` finding). The always-error rows (checker rows, reference and shape errors) and `holdout_not_sealed` (warning) are unchanged.
- `tvl-lint --realizations <module>` prints one row per requirement (state `realized`, `not_realized`, `too_few_examples` or `-`) and exits 1 when a blocking requirement is not realized. The row computation lives in `tvl.realizations` and is shared with the lint.
- Examples `spec/examples/realizations-1.8/` and conformance family `realizations`.
- TVL 1.8, gate side of RFC 0013: `tvl-ci-gate` leaves the promotion monitors of a requirement with `blocks_promotion: false` out of the join and reports them (`blocks_promotion: false` on the monitor's evidence entry; RFC 0014 below replaces the first draft's `summary.non_blocking_not_met`, which was never released, with a per-Requirement verdict table and `requirement_verdict` on each monitor); a checker `zero_tolerance` monitor uses the existing gate rows; a promotion `aggregate_bound` monitor (`exact_aggregate_v1`, source `evaluation_set`) is judged from `monitor_outcomes.<monitor>: {n, sum, complete}` in exact rational arithmetic (`UNKNOWN(incomplete)`, `UNKNOWN(insufficient)`, `UNKNOWN(aggregate_precision_limit)`). `spec/grammar/tvl-measurement.schema.json` admits that outcome shape beside the unchanged `{n, k, ...}` shape. New readiness issue `realization_count_mismatch` (same exit behaviour as `missing_monitor_counts`): for a realized requirement, the `n` of each promotion monitor equals the Holdout count of its Realization (at most that count with `among`). A 1.8 module whose blocking requirement is not realized is refused by `tvl-ci-gate` with the lint code.
- Changed for 1.8 modules only: a promotion `aggregate_bound` monitor, which `language.md` and the RFC 0005 text forbade, is allowed and authorizes `deploy: if_promoted` for the same requirement. Below 1.8 it is still refused; the 1.5 conformance case `aggregate-deploy-if-promoted` is unchanged and `realizations/aggregate-deploy-if-promoted-18` is its 1.8 counterpart.
- Conformance: `promotion/realization-*` cases and the case kinds `promotion_monitor` and `gate`.
- Documentation: the language reference section "TVL 1.8: Requirements and Realizations" (the evidence rule in plain language, the report command, a worked example), the formal semantics companion (§12.7.1: Definition 12.30 "Realized" and Lemma 12.1 "minimum k"; the Lean proof is not yet formalized), and the example `spec/examples/realizations-1.8/03-release-gate-on-eval-set.tvl.yml`, the 1.8 twin of `runtime-1.3/14-release-gate-on-eval-set`.
- RFC 0014 (accepted 2026-12-08): one verdict per Requirement and promotion monitor (`met`, `not_met`, `design_too_small`, `not_shown`, `NoDecision(<reason>)`), a function of the monitor's own answer. `tvl-lint --realizations` gains the columns `monitor`, `limit`, `best_bound`, `pass_good`, `pass_limit` and `verdict` (one row per monitor, `*` for several) and a planning note when the chance of passing at half the limit is below 80 %; the "clean holdout examples support" note is removed. `tvl-ci-gate` prints a per-Requirement table after `Reason:`, and each promotion monitor in the JSON evidence carries `requirement`, `limit`, `upper_bound`, `lower_bound`, `minimum`, `pass_good`, `pass_limit` and `requirement_verdict`. `summary.non_blocking_not_met` and the text line "Non-blocking monitors not met" are removed. The language reference result `too few examples` is now `design too small`, and `not shown` is added. No schema, state or diagnostic-code change; gate decisions are unchanged.
- `--version` on all 11 console scripts (`tvl-parse`, `tvl-lint`, `tvl-validate`, `tvl-ci-gate`, `tvl-config-validate`, `tvl-measure-validate`, `tvl-check-structural`, `tvl-check-operational`, `tvl-compose`, `tvl-microsim-bridge`, `tvl-compile-runtime`): prints `<tool> <tvl-spec version>`, read from the installed package metadata, and exits 0 (issue #258).

### Fixed

- Public pages (the book, `README.md`, `docs/`, the support-bot project, the editor README and the website pages) agree with the tools: constraint syntax (`=`, lowercase `true`/`false`, quoted words, brace sets), `tvl-ci-gate ... --config` and its text output, the bundle's `evaluation` block and `module_id`, monitor outcomes with `n`, `k`, `u` and `pl`, `min_samples` on a floor, floors enforced against the packs given to the command, language version 1.9, the narrowing checks of `tvl-compose`, and what the proofs and the gate do and do not establish. CI recipes stop at the first failing command. `tests/test_public_page_snippets.py` runs every module, bundle, constraint and command line printed on those pages.
- The proof-scope lints (`outside_proved_subset`, `inadequate_precision`) no longer say the proofs guarantee anything about the Python encoder; they name the construct the Lean model leaves out.
- Removed dead code: the second reference check of the configuration evaluator (`unknown_reference`, `illegal_ident`) can no longer be reached, because the shared parser refuses every undeclared or illegal name first. The error code catalog lists the codes the configuration check can give.
- RFC 0015 section 2.7 and 2.10, constraint text: one parser serves `tvl-check-structural`, `tvl-config-validate` and the lints (the second, regex parser is deleted). `a => b => c` is right associative; `==`, `True` and `False` are refused with a message naming `=`, `true` and `false`; an unquoted word names a declared TVAR, else a string (`ambiguous_bare_word`, `unknown_bare_word`); a number may have an exponent, at most 40 significant digits and an exponent of at most 308, wherever the toolchain reads a number exactly (also in YAML). Equality in UNSAT cores is printed `=`.
- A one-value boolean domain (`[true]`) is exactly that value in the solver, the configuration validator and `encode`. A boolean is not a number, in `encode`, in domains, and inside tuples. A tuple value written as a YAML list is accepted by `tvl-config-validate`. An empty value set is a clean `empty_domain` error, not a traceback. `tvl-check-structural` and `tvl-config-validate` report the error `code` in JSON and text.
- Constraint text follows `tvl.ebnf` exactly: `in` takes a nonempty brace set, `+1`, `1.` and `1e` are not numbers, one `not` per unary, lowercase keywords. The exponent limit is on the normalised value and a number is read exactly or refused (no binary64 fallback, so a tiny literal is never read as zero). `tvl-config-validate` runs the solver's type check over every atom first (`n > 1.5` for an `int`). A quoted `'true'` is a string in the lint. Duplicate TVAR names are refused by `tvl-check-structural` and `tvl-config-validate` with `duplicate_tvar`. The lint's power comparison no longer builds a huge power on a tie.
- RFC 0015 section 2.7, one type check: `tvl.constraint_typing.check_formula`, written from the typing rules of the formal semantics section 4, is the only code that decides whether a constraint atom is well typed. The lint, `tvl-check-structural` and `tvl-config-validate` call it, with one code, `constraint_type_mismatch`; `structural_ill_typed_atom`, `constraint_operator_type_mismatch`, `unsupported_strict_interval`, `unsupported_structural_literal`, `invalid_interval`, `non_linear_structural` and `empty_formula` are removed (a parse error is `invalid_structural_expression`). `m = 1` with an `enum[str]` and a tuple of the wrong length are type errors in every tool; strict integer intervals (`0 < n <= 2`) are valid; `n < '1'` and `a < b` are parse errors; a quoted `'1'` is never coerced to a number in the lint or in a domain value. A number is typed by its value (`2.0` is an integer); interval bounds are typed like comparison bounds; a bare word in a set that names a TVAR is refused; `1e` followed by thousands of zeros is read, not refused by the interpreter's digit limit.
- Derived constraints are evaluated over exact rationals and read by the grammar of `tvl.ebnf` (a coefficient before `*`; no parentheses, unary signs, `==` or comments); the number limits apply to `env.context` values; a string, `null` or a bool is `non_numeric_derived_symbol`. Remark 5.1 of the formal semantics is corrected accordingly.
- A small number literal with a large sample count no longer takes tens of seconds in the lints (power comparison by logarithm, exact on ties).
- RFC 0015 section 2.7, constraint text, second outside review: `tvl.constraint_analysis.analyse_structural` returns the complete, ordered issue list of a module's constraints (parse, bare-word and type issues of every formula, each with `constraint_index` and `path`), and the lint, `tvl-check-structural` (the `issues` of its refusal, JSON and text) and `tvl-config-validate` all report that list. Each of `expr`, `when` and `then` is parsed alone and the solver joins an implication from the parsed trees, never from text (a `when` such as `x = 1) or (x = 2` is a parse error, not a tautology). A structural formula that is not a string, a list included, is `invalid_constraint_expression` in every tool.
- Numbers are exact rationals from token to comparison: a number literal is an `int` or an exact `ExactNumber`, never a binary64 float, so `x != (2e308)` on a tuple domain no longer fails with an infinity; range bounds of a domain are exact (an integer range above 2^53 keeps its bounds in the legacy solver). The suggested bound of a repair candidate is computed exactly.
- Domain membership is by exact value and type family, not by Python class: `1.0` is a member of an `int` range containing 1, of an `int` set and of a tuple component (`Domain.encode` for `int`); `true` is no number, `1.5` is no integer, a text is no number. The solver's witness check, the configuration checker and the lint use the one `Domain.contains`. The configuration digest is unchanged.
- The derived-constraint lint reads the derived text through the evaluator's tokens (`tvl.operational.derived_tokens`): `env.context.n >= 1e-3` is clean. The second tokenizer (a regular expression over derived text) is deleted.
- `spec/grammar/tvl.ebnf`: the typing comments state the rules T-Eq, T-Cmp, T-Interval, T-TVarEq, T-TupleVarEq and T-Mem of the formal semantics (section 4), for scalars and tuples (`enum[int]` compares with `int`).

### Fixed (RFC 0015, accepted 2026-12-13: last batch for the gate and the constraint language)

- Duplicate flattened paths in `environment.context` (`a.b: 1` beside `a: {b: 2}`) are refused whether or not a constraint reads them: `tvl-lint`, `tvl-check-operational`, `tvl-config-validate`, `tvl-measure-validate` and the gate report `duplicate_assignment_path` at `environment.context`.
- `tvl-measure-validate` runs the gate's evidence-identity check before it reports a bundle ready; a bundle measured on another dataset, snapshot or module is `evidence_mismatch`.
- `tvl-config-validate` requires `module_id`, as the gate does. An empty `module_id` is a schema error on the command line. RFC 0015 section 2.2 says so.
- A plain YAML scalar that is a number in the TVL grammar (`1e-3`, `1E3`, `-2e+5`) loads as a number everywhere; a quoted one stays text. No example or fixture changed meaning.
- The chance decision compares the exact binomial tail at the threshold, in rational arithmetic up to 10,000 trials, and the quantile is only reported: a bound equal to the threshold passes. Above 10,000 trials the quantile decides, and a result within a relative 1e-9 of the threshold counts as failing. The report text and the printed bound never contradict the verdict.
- A present `null` objective entry is malformed in the library as on the command line, never missing evidence.
- An explicit `tvl_version: null` is `unknown_tvl_version`, and the version is checked first in every command and library function (`tvl-validate`, `tvl-lint --realizations`, `tvl-microsim-bridge`, the loader before its pack check, the structural, operational, configuration and measurement functions). The compiler and the composition functions keep their own checks.
- A band without `alpha` inherits `promotion_policy.alpha` in the schema, the lint and the gate; the alpha in force must be above 0 and below 0.5 (`invalid_band_alpha`).
- `proofs/README.md` states the hypotheses of the SMT theorems as `PROOF_SUMMARY.md` does.
- Messages no longer repeat a submitted value or a whole formula: the count in a `realization_count_mismatch` message, the formula in `unsupported_derived_expression`, the entry and the extra keys in `malformed_structural_constraint`, and an unknown key of an objective entry.
- A structural constraint is exactly `{expr}` or `{when, then}`; any other key set (a guard beside an `expr`) is refused by the schema, the lint, the solver and the configuration checker.
- The configuration checker evaluates a structural formula on the assignment as written, with no normal form, so the solver's expansion limit (`v in {1..7}` for five variables) no longer makes it report `invalid_structural_expression`.
- Every declared domain member must have the declared type, checked where domains are read: the solver and the configuration checker refuse `n: int` with domain `[1.5]`, as the lint does.
- Callable protocols are part of a type: `callable[P]` and `callable[Q]` do not compare (`constraint_type_mismatch`).
- The derived lint accepts exactly what the operational parser accepts; `==` is refused by both.
- RFC 0015 section 2.6 says the gate asks for calibration evidence for every declared CVAR and can refuse a candidate that does not consume it; section 2.7 states the normalised-exponent rule once.
- `spec/examples/multi-tenant-router.tvl.yml` writes its value set with braces, as the grammar requires. A test validates every shipped example. The error code catalog has `invalid_domain`, `slo_violation` and `band_violation`.
- `docs/reference/known-limits.md` lists the inputs that are not fixed, with the way around each.

### Fixed (RFC 0015, accepted 2026-12-13: composition, version and language reference)

- Final review of the promotion gate (RFC 0015 2.2 to 2.4): `module_id` of a configuration and of a bundle is compared directly by one function (an empty, blank, non-text or absent id is refused, in the gate and in `tvl-config-validate`); the schemas require a non-empty string. Two assignments that flatten to one variable path are refused as `duplicate_assignment_path` wherever a configuration is read, and so are numbers whose exact text is not the value their JSON form gives (`assignment_number_inexact`), so two settings never share a digest; the same duplicate rule covers the legacy mapping of declarations and the pinned `environment.context`. Margins, residuals, variances and band bounds are formed exactly from the decimals the numbers are written as and converted to a float last (`tvl.gate_numerics`), in Welch, paired, TOST and `tvl-measure-validate`: a mean exactly at a margin or on a band edge is a tie, a variance no longer underflows or overflows, and a finite `std` is no longer refused for its square. A chance constraint passes its confidence to the beta quantile as it is. An incumbent bundle without a chance outcome is accepted; every supplied chance and monitor outcome has one closed shape in both bundles, in the library and on the command line. Every schema pattern ends with `(?!\n)$` and every Python check of contract text with `\Z`, so a trailing newline no longer passes. A band's alpha must be above 0 and below 0.5 (schema, lint `invalid_band_alpha`, library). Text corrections: non-blocking monitors do not decide, the deprecated `chance` summary is not reachable, and the satisfiability statement carries its domain restriction.
- `min_samples` on a monitor matched by a pack floor must equal the floor's value after defaults, in the module, in later overlays and in later packs; omitting it inherits the floor's value. A different value is the composition error `floor_min_samples_mismatch`, naming the field and both declarations. Before, a module could raise `min_samples` until the floor's breach verdict never appeared.
- `tvl-compose` and `tvl-compile-runtime` give the same answer for the same packs in the same order: floor-only monitors stay in the accumulated result between packs and the compiled contract filters them afterwards.
- One order for every command that reads a module and packs (`tvl-compose` plain, overlay and `--meet`, and `tvl-compile-runtime`): the packs are validated first, the floor records are rebuilt from them, and only then are the files linted and composed. Compiling a composed file with its pack, composing an overlay of it with its pack, and meeting it with its pack no longer fail with `tenant_floor_outside_pack`; the compiled contract equals the contract compiled from the source with the packs. `--pack` can now be combined with `--meet`.
- A `min_samples` or `max_unresolved_fraction` that only one operand of a meet states is kept, whichever operand that is; it was dropped when only the second one stated it, so a value that differs from a floor passed unnoticed.
- A meet's decision content no longer depends on operand order; the pack name and the monitor and requirement names come from the first operand (they used to come from the second).
- `1.6` is a known language version again (read with the constructs of 1.5). `environment.snapshot_id` and the schedule anchor share one RFC 3339 reader, so a leap second compares as the instant after 23:59:59.
- A floor is enforced against the packs given to the command that runs; a module file carries no floor record. Composing an output file again with the same packs now succeeds and changes nothing (floor-only output used to fail on reuse), and the same file with a raised `min_samples` is `floor_min_samples_mismatch`. The last step before `tvl-compile-runtime` or the promotion gate must be given the packs.
- A meet no longer depends on operand order: the operand that owns a floor decides, so `meet(a, b)` and `meet(b, a)` give the same result or the same error, and a plain monitor that omits `min_samples` inherits a retained floor's value on either side.
- Every explicitly declared `tvl_version` must be a known language version ("1.0" to "1.9"); a plain module declaring `"99.0"` is now `unknown_tvl_version` in every command that loads a module or a pack. A document that declares no version stays valid where it was.
- `environment.snapshot_id` accepts an RFC 3339 leap second (second 60 only at 23:59 UTC after the offset is applied), lowercase `t` and `z`, any numeric offset and any fraction; calendar dates are checked, including leap years.
- The language version is 1.9 (RFC 0015). Every rule keyed to exactly 1.8 (the realized rule, `blocks_promotion`, the checker `zero_tolerance` violation, the promotion `aggregate_bound` monitor) holds for 1.9; the pack grammar, schema text and lint agree on the accepted versions 1.3, 1.4, 1.5, 1.7, 1.8 and 1.9.
- `environment.snapshot_id` must be an RFC 3339 timestamp (new lint code `invalid_snapshot_id`); the scope checks (`invalid_scope`, `scope_prefix_mismatch`) now also run for tuned variables; `legacy_objective_epsilon` is an error, as the schema already refused the key.
- The dropped-clause message of `tvl-compose` says how to waive a derived clause (its JSON mapping), and the language reference shows it.
- Documentation: the configuration-check codes `domain_violation`, `missing_assignment`, `unknown_assignment` and `constraint_failed` are in the error code catalog; README and docs index state the current version; `summary.non_blocking_not_met` is no longer described; the `outside_proved_subset` lint is no longer called missing.
- Composition keeps every number exact: no value passes through binary64 in the pack composition, the meet, the overlay checks of `tvl-compose` or the YAML writer. Integers stay integers (a bound of 9007199254740993 is not rounded), a decimal that binary64 cannot hold is written as its exact decimal, bands and thresholds compare as exact rationals (the 1e-9 band tolerance is removed), and a composed file read again gives exactly the values of its source.
- Every pack given to a command holds in its result, in `tvl-compose` plain, overlay and `--meet`, and in `tvl-compile-runtime`: the packs are composed after the meet, a pack monitor is held against every module monitor of its effective key (an agent monitor of the same key as a floor-only monitor can no longer escape), and the meet no longer depends on operand order when a pack is given. A primary and a burn monitor of one pack that share a requirement no longer give a false `runtime_name_collision`.
- A raw meet of two modules is defined only for the runtime sections: other sections that differ are the error `meet_incompatible_sections` (use an overlay), and the result takes the newest `tvl_version` that either operand states. New conformance cases in `composition`.
- A pack requirement that no pack monitor observes is the error `pack_requirement_unmonitored` in `tvl-lint`, `tvl-compose` and `tvl-compile-runtime`; before, composition dropped it without a message.
- An overlay identifies a structural clause by its parsed formula, not by joined text: `a => b => c` and `{when: "a => b", then: "c"}` are different clauses, so the overlay of one by the other is a dropped clause.
- `unknown_tvl_version` is the first finding for a module or a pack in every command and library function; a pack declaring an unknown version no longer gets `declared_version_below_constructs`.
- Composition, last fixes (RFC 0015 sections 2.5, 2.8, 2.9): a module that composes with a pack compiles with it, to the contract of the composed file (the packs are composed in before a value they supply is required); an omitted `min_samples` stays omitted through a meet, an overlay and a pack composition until a floor is matched to it; a meet of two packs works on the command line and gives the tighter value of each; the result of a meet writes its lists in one canonical order and blocks promotion when either operand does; a pack's second monitor of a requirement (a burn monitor) attaches to the requirement of the result that has the same identity, whatever it is called; `tvl-compile-runtime` compiles every rule the module wrote, including one that watches a monitor of a floor; the overlay reads derived bounds with the operational reader, so `<= 1e2` to `<= 9e1` is a tightening; the known-version check is the first check of the library compiler; a meet takes the newest explicit `tvl_version` whichever operand states it; every number the YAML writer emits is read again as the same exact value. An overlay compares the effective band alpha (the band's own, else the policy's of the same document), so raising `promotion_policy.alpha` loosens an inheriting band and is refused.
- Changed (breaking): on a monitor matched by a pack floor, `max_unresolved_fraction` is fixed by the floor exactly as `min_samples` is (RFC 0015 section 2.5). A lower value could hide a breach (a window with more unresolved units than the fraction tolerates may be `UNKNOWN(unresolved)` instead of `BREACHED`), so it must equal the floor's value (exact numbers) or be omitted, and omitted inherits the floor's value; a different value, higher or lower, is the new composition error `floor_max_unresolved_fraction_mismatch` in `tvl-compose` (plain, overlay, `--meet`) and `tvl-compile-runtime`. A monitor no floor matches keeps its rule. An omitted value stays omitted through a meet, and `tvl-compose A --pack F --meet B` lints only the final result. New conformance cases `floor-max-unresolved-fraction-*`.

### Changed (breaking: RFC 0015, the promotion gate judges the whole contract)

- `module_id` is required in both bundles and in the configuration and must be the module's (`evidence_mismatch` at `<role>.module_id`, `invalid_configuration` with issue `module_mismatch`); the readiness code `measurement_module_mismatch` is gone. Supplied chance and promotion-monitor outcomes are validated in both bundles, a present but empty chance outcome is malformed, and an evidence section that is not a mapping is refused (`malformed_evidence_section`). Conformance `P53` to `P60`, and the rule test `tests/test_gate_evidence_rule.py` (every removed or corrupted field never promotes, with a reasoned allow-list).
- The gate refuses evidence it used to repair: banded objectives follow the one-form and pairing rules, a banded objective missing from the incumbent never promotes on the library path, a `chance_outcomes` entry without `violations` is refused, `violations` above `trials` is `contradictory_counts`, an evidence name the module does not declare is `unknown_evidence_name`, and a count-form monitor outcome states `n`, `k`, `u` and `pl` (and `complete` for zero-tolerance); none defaults to 0. Conformance `P41` to `P52`.
- `tvl-ci-gate <module> <incumbent> <candidate> --config <candidate-config>`: `--config` is required. The gate checks, in order, the module and its lint, the schemas, the candidate's validity (domains, structural constraints, derived preconditions against the module's pinned environment, and `evaluation.config_digest`; refusal `invalid_configuration`), the evidence identity (`evaluation` block against the module's evaluation set and snapshot; refusal `evidence_mismatch`), readiness, and only then the statistics. `tvl-config-validate --json` prints `config_digest`.
- A measurement bundle has an `evaluation` block (`dataset`, `snapshot_id`, `seed`, `digest`, `config_digest`) and exactly one closed form per objective: `samples` (with `paired`) or `mean`/`std`/`n` (`n` an integer >= 2). The block is the producer's declaration, not proof. Both arms of an objective use one form (`mixed_evidence_form`); `paired: true` needs equal-length samples (`paired_evidence_invalid`). Non-finite, boolean or string numbers and unknown keys at any level are schema errors; error messages never echo values. A banded objective's mean exactly on a band edge never passes.
- Removed: the policy-only form and `--policy`, the top-level `objectives`, `chance` and `summary` maps, the `p_value`/`delta` precomputed path of `epsilon_pareto_gate`, and the cross-check of a stated statistic against samples. New helper `tvl.operational.check_derived_preconditions`.
- `book/support-bot`, `spec/examples`, `spec/measurements` and the conformance cases use the new bundle and command; `ci-example.yml` stops at its first failing command. New conformance cases `conformance/cases/promotion-gate/P01` to `P40`.
- Documentation: the `limit` column of the per-Requirement table is the exact declared limit, never rounded (the text said both).

### Changed

- Website dependencies: seven unused packages and the axios override are removed from the lockfile (issue #257).
- The book drops an unreferenced 350 KB screenshot from `tvl_book/figures` (issue #260).
- The Guided Walkthrough's automation step runs `test_all_examples.sh` (issue #234).
- CI: every job has a timeout, and the Website Build timeout is 30 minutes, since its Playwright Chromium install took about 15 minutes in an observed run. In the CI, Lean Proofs and DCO workflows, pull request runs cancel the runs they supersede, and runs of other events, such as a push to `main`, are never cancelled by a later run (issue #237).

### Fixed

- A `protocol` requirement whose selectors set different fields (one `tool`, another `status` or `ref`) no longer crashes `tvl-validate`, `tvl-lint` and runtime composition with a raw `TypeError`; duplicate detection still treats reordered selectors as the same requirement (issue #229).
- A composite arm `tuned_params` entry that is a list or a mapping is reported as `invalid_tuned_param` with its path, instead of crashing `tvl-validate` and `tvl-lint` with `unhashable type` (issue #230).
- A boolean is no longer taken as an integer: `tvl-lint` reports `invalid_max_trials`, `invalid_parallelism` and `invalid_convergence_window` for `true`, and configuration validation rejects `true`/`false` assigned to an `int` or `float` TVAR or to a numeric enum member (issue #244).
- NaN and infinities are rejected where a finite number is required: `tvl-validate` and `tvl-lint` report band `target` bounds, `center` and `tol`, `promotion_policy.min_effect` values, the hypervolume convergence `threshold` and `exploration.budgets.max_spend_usd` (now also checked by the linter, `invalid_budget_max_spend`); `tvl-check-operational` rejects a non-finite `max_spend_usd`; and `tvl-measure-validate` reports a non-finite observed objective value as `non_finite_observed` and never treats a band with a NaN bound as satisfied (issue #252).
- `tvl-microsim-bridge` exits 2 with a one-line `Error:` message when its spec is missing or does not parse, instead of a traceback; with `--dry-run` it also prints an `{"ok": false, "error": ...}` JSON object (issue #159).
- `tvl-config-validate` reads escaped quotes in constraint values the way the structural parser does, and splits `and`/`or` only outside quoted strings; an unterminated quoted value is a parse issue (issue #246). Inside a quoted value a backslash now escapes the next character, so `"\d+"` reads as `d+` and `"C:\path"` as `C:path`, as in the structural checker. An unquoted value containing a quote character (for example `don't`) is now rejected as a constraint parse error instead of accepted; a compound expression with such a value reports `constraint_parse_error` instead of `unsupported_interval`.
- `tvl-check-structural --candidate-file` splices a `relax_bound` repair at the bound's own position, so it no longer rewrites the wrong variable's constraint (issue #247).
- `tvl-check-structural` no longer crashes on a lone surrogate in an enum value: `witnessId` is `w-` plus 16 hex digits of a SHA-256 over the ASCII-escaped JSON form of the witness, and a list-valued witness gets an id instead of a `TypeError` (issue #250). Witness ids are now deterministic across runs and processes. The id format changed (earlier builds gave `w-` plus 6 digits from a per-process salted hash), so ids from earlier builds do not match.
- `tvl-compile-runtime` keeps every requirement the module declares when it compiles with packs; only floor-only pack requirements are excluded (issue #134).
- The CLI prints the promotion-gate reason from the evidence summary for core modules instead of an empty reason (issue #138).
- `tvl-compile-runtime` reports an unwritable `--out-dir` as `io_error` (path `out_dir`) instead of `schema_error`. An unexpected internal error is no longer reported as `schema_error`: any exception other than `ValueError`, `OSError` or `OverflowError` now propagates as a traceback. Malformed input and unreadable or missing module and pack files keep `schema_error` (exit 2). The module lint reports an integer too large for a float (for example `10**400`) as a coded issue instead of raising `OverflowError`: `invalid_min_effect` for `min_effect`, `invalid_band_target`, `invalid_band_center_tol` and `invalid_band_alpha` for a banded objective, `invalid_alpha` for `promotion_policy.alpha`, `invalid_chance_threshold` and `invalid_chance_confidence` for chance constraints, `invalid_convergence_threshold` for `exploration.convergence.threshold`, and `constraint_value_out_of_domain` for a structural constraint literal (issue #226).
- `tvl-check-operational` rejects a NaN, an infinity or a boolean in `env.context`, and no longer crashes on a decimal integer literal beyond the float range (for example one of 400 digits). As an `env.context` value that integer is reported as `non_numeric_derived_symbol`. An infinite coefficient such as `1e400` in a `require` (`env.context.x * 1e400 <= 5`) is `unsupported_derived_expression`, not blamed on the symbol it multiplies (issue #245). A very large right-hand literal in a `require` no longer crashes either (issue #224). For a `require` of the form symbol `<`, `<=`, `>`, `>=`, `==` or `=` value whose right-hand literal is an integer beyond the float range, the message names the float range only when that expression, with the literal replaced by 0, passes the derived checks other than the comparison itself; otherwise the ordinary issue for the same expression with a small literal is reported, for example `unknown_derived_symbol` for `env.context.zz` or `derived_invalid_symbol_reference` for `env.other.x`. Any other form, such as `env.context.x !=` followed by a 400-digit integer, keeps the form message. Neither kind of `require` is ever a traceback. A positive `max_spend_usd` beyond the float range is `invalid_budget_max_spend` in both `tvl-validate` and `tvl-check-operational`. The lint also reports a banded `center` beyond the float range as `invalid_band_center_tol`.
- The runtime trace reader raises `TraceError` for a non-string identity field instead of a `TypeError` (issue #251).
- `tvl-compose` parses bound clauses in linear time; a crafted clause no longer triggers regex backtracking that took minutes (issue #238).
- Promotion: for aggregated-stats comparisons, an arm with samples is tested on the `n`, `mean` and ddof=1 `std` its samples give, so a mixed pair reports the real incumbent. The samples are authoritative. A stated `mean`, `std` or `n` on such an arm is only a cross-check: `n` must equal the sample count, a stated `mean` must agree with the sample mean to the precision it is written with (half a unit of its last decimal place, read from the shortest decimal string of the stated value, so a `np.float32` `0.701` has three places and an integer's unit is 1), with a relative floor of 1e-9 of the sample value so that float64 values written at full precision (Python floats, `numpy.float64`) agree; a float32 value is compared as an exact float32 number, so a full-precision float32 statistic may disagree, and statistics should be computed in float64; a `decimal.Decimal` stated value never agrees; a stated `std` must agree in the same way with either the ddof=1 or the ddof=0 sample std. A stated value too large to convert to a float disagrees instead of raising. A disagreement gives `NoDecision` with `missing_statistical_evidence`, reporting the samples' `n` and `mean`, whichever way the gate is invoked, `tvl-ci-gate` included. An arm whose mean, std or n cannot be determined is reported, never read as 0 (issue #262). A banded candidate called directly with a missing mean or std still reads it as 0.0.
- Promotion: upper-tail p-values are computed with `t.sf`, so a small p-value no longer clips to the underflow floor; no verdict changes (issue #263).
- The SpecViewer download revokes its object URL after the click, also when the click throws (issue #235).
- The SpecViewer and Examples preview apply only the latest request, and SpecViewer's Copy and Download stay disabled until content loads (issue #236).
- Every website fetch rejects a non-2xx response, so an error page is never shown or copied as file content (issue #240).
- The Examples preview shows a failed load as an error message; Copy reports the error and does not copy it or show success (issue #240).
- The Specification page shows an error message in both tabs when the language guide or schema reference fails to load, instead of leaving them blank (issue #272).

## [1.6.1] - 2026-11-21

### Fixed

- `tvl-compile-runtime` stamped compiled contracts with toolchain version `1.5.0` in the 1.6.0 release. The default stamp is now the installed package version (`tvl.__version__`), so it follows every release.

## [1.6.0] - 2026-11-21

### Added

- DRAFT TVL 1.7 constructs (RFC 0011 Part A and RFC 0012, not accepted): an `external: model_released` trigger with a sealed `match` catalogue, a `schedule: {every_days, anchor}` trigger, rule fields `admit` and `protects`, and `episode.closure_scope` (`any_generation` | `since_head_move`). Release rollback (`target: release_rollback_target`) is deferred and rejected with `release_rollback_deferred`. Version-gated: a module using them must declare `tvl_version: "1.7"` (`declared_version_below_constructs` otherwise). New lint errors: `trigger_action_unsupported`, `trigger_repeat_unsupported`, `schedule_anchor_out_of_range`, `admit_without_model_event`, `admit_tvar_type`, `admit_needs_match`, `protects_required`, `protects_without_promotion_monitor`, `protects_on_monitor_trigger`, `protects_unknown_requirement`, `release_rollback_deferred`. `tvl-compile-runtime` refuses these constructs with `unsupported_construct` (projection format /4 is not implemented).
- DRAFT `spec/grammar/tvl-release-acceptance.schema.json` (`tvl-release-acceptance/1`, RFC 0012 §2.2) and `tvl.release_acceptance.validate_acceptance` (`acceptance_record_invalid`).
- DRAFT reference relation `tvl.runtime_conditions.conditions_trace` over recorded histories (external events, schedule ticks, optimize attempts, acceptance records, head generations, generation-scoped episode closure) and conformance families `conditions` and `release`, plus `external-*` and `release-*` semantic traces. It never executes an action.

- Guide note "Enforcing local guards" in `docs/guides/requirements-monitors-responses.md`, pointing to the Traigent SDK's `traigent.runtime` guard classes.
- Info diagnostic `outside_proved_subset`: emitted once per construct family present (`cvars`, `policies`, `composites`) that the Lean proofs do not model. Diagnostics with the new `info` severity are printed and included in JSON output but never affect `ok` or the exit status of `tvl-validate`, `tvl-lint` or `tvl-compose --validate`.
- `tools/claim_audit`: a paragraph-level audit of the claims in the published documentation.
- Error `structural_undecided_without_solver`: without OR-Tools, the fallback structural search no longer reports an UNSAT it has not shown. It reports SAT when it finds a witness, UNSAT only when it tried every value of every domain, and otherwise this error (`tvl-check-structural` exits 2, JSON `status: "undecided"`).
- Gate decision `Error` with code `zero_trials`: a chance constraint with zero trials or no trial count makes its check undefined (Definition 9.8), so the gate returns `Error` before any other branch, instead of `Reject`. When the gate returns it, `tvl-ci-gate` prints `Decision: Error` and exits 2 (canonical `chance_outcomes` with `trials` 0 or missing are a schema error at load, exit 2; a deprecated `chance` summary with `summary.trials: 0` reaches the gate and gives `Error`).
- Error `duplicate_key`: a YAML mapping that repeats a key is rejected at parse time (RFC 0001 §3.5(4)); the message names the key, line and column. A key that overrides one inherited through `<<` is not a duplicate.
- `tvl-check-structural` JSON field `exact_assignment` (and `StructuralResult.exact_assignment`): the witness with every numeric value as an exact decimal or `"p/q"` string, tuple components included. The existing `assignment` field keeps plain binary64 numbers for compatibility and can merge distinct grid points. The text output prints the exact witness.
- Undecided results of `tvl-check-structural` (exit 2, JSON `status: "undecided"`), each with its own error code: `structural_encoding_overflow`, `structural_solver_inconclusive`, `structural_witness_unverified`, `structural_witness_too_large`, `structural_ill_typed_atom`, `structural_non_finite_domain`, `structural_unresolved_domain`, `structural_pair_table_too_large`, `structural_expansion_too_large` and `structural_value_too_large`. The checker reports one of these instead of a SAT or UNSAT it cannot show.
- Lint error `non_finite_domain_value`: NaN or an infinity in a TVAR domain.
- Parse-time error `complex_mapping_key`: a YAML mapping key that is a mapping or a sequence is rejected.
- YAML loading limits: merge keys (`<<`) may copy at most 100,000 key/value pairs in total, a float literal may have at most 400 digits and an exponent within ±400, and a document nested too deeply to parse is rejected. Each is a YAML parse error.
- Lint error `accept_over_judge_max`: an `accept` block on a `judge_max` ensemble aggregate is rejected, because `judge_max` takes no vote for `accept` to read (owner ruling 2026-10-25; RFC 0002 errata).

### Changed

- Book source links (`website/client/src/book/sources.ts` `PINNED_COMMIT`) now pin `aa70d56`, the commit that carries the 2026-10-25 owner rulings, instead of `58f35ba`.
- Specification page corrections: version compatibility table, scoped overlay narrowing, budget-check responsibilities, assurance-scope table, a decision table for `chance_constraints` versus a promotion monitor, and the authority section.
- Publication review corrections across the documentation, including the error code catalog (new entries for operational-check, calibration-readiness and document-shape codes, and a statement of which tool codes it does not list yet).
- Formal semantics: derived constraints admit strict `<` and `>`, matching the grammar and the reference checker; a strict atom is false at equality.
- `exploration.budgets.max_spend_usd: 0` is valid and means no paid spending is allowed; `tvl-check-operational` accepts it and reports `invalid_budget_max_spend` only for a negative value.
- A repository-wide source authority rule: the formal semantics governs meaning, the grammar and schemas govern syntax, accepted RFCs govern where the semantics is silent, the Python implementation is reference behaviour, not normative, and the docs are informative (language reference and `GOVERNANCE.md`).
- `SECURITY.md` supported versions: 1.5.x supported, 1.3.x–1.4.x best effort, below 1.3 not supported.
- Formal semantics diagnostic tables now list the codes the implementation emits (for example `unknown_derived_symbol` in place of `derived_env_undefined`, and the `outside_proved_subset` info diagnostic).
- Grammar (`spec/grammar/tvl.ebnf`): `str` is admitted as a tuple component (`tuple[int, str]`), matching the schema, the semantics and the implementation; `str` is still not a top-level type. The website copies are synced.
- RFC 0002 errata: the owner accepted on 2026-10-25 the 2026-10-24 resolution that a judging failure under `judge_max` excludes only that candidate.
- Formal semantics: a range `resolution` is optional, matching the grammar; the default step is 1 for an `int` range and 0.001 for a float range (§2.4). The language reference and the book now say the same; a float range inside a tuple component still needs a `resolution` in the schema.
- RFC 0001 errata: the certificate field `target` (`TargetProperty`) is a closed, opaque identifier string with no nested fields (RFC 0001 §11).
- RFC 0002 errata: definitions of the telemetry measures `vote_margin`, `vote_agreement` and `gate_margin_pass_rate`, taken from the reference runtime (RFC 0002 §11).
- Publication review corrections to the website pages and book chapters.
- Formal roadmap (`formalization/tvl-formal-roadmap.md`) rewritten as a status page: it records which core results exist on paper and in Lean, with their scope, and lists the remaining work without dates.
- Formal semantics §11.1 lists the core results already proved in Lean and the areas that remain; the proof of Theorem 7.1 counts the size of set and tuple atoms instead of treating every atom as constant time.
- Float range TVARs are encoded by exact grid index (Definition 3.6) instead of being scaled by a precision of 1000. Only legacy `min`/`max`/`precision` float domains keep the precision scaling.
- Ordering comparisons (`<`, `<=`, `>`, `>=`) and intervals are allowed on enums whose values are all numbers (T-Cmp, T-Interval); string enums still reject them.
- The domain model (`tvl.model`) gives a float range inside a tuple component the default step 0.001 when it has no `resolution`, instead of raising an error. The JSON Schema still requires the `resolution` there, so such a module is still a schema error.
- Repeated enum members are treated as one set member by `tvl-check-structural`; `tvl-validate` still reports `duplicate_domain_value`.
- `tvl-ci-gate --help` no longer describes the tool as a dry run.

### Fixed

- Enum domains are checked: `enum[str]`, `enum[int]` and `enum[float]` reject members of another type with the lint error `invalid_enum_domain`, and the module schema enforces the same member types, so configuration and structural validators reject them too (issue #157).
- The module schema tightens bounds that only the lint enforced (chance-constraint `threshold` and `confidence`, banded `tol` and `alpha`, a required `exploration.strategy`, `convergence` window and threshold); `tvl-validate` keeps reporting the documented lint code for them instead of the generic `schema_error` (issue #156).
- `tvl-ci-gate` lints every full module before deciding, where it linted only TVL 1.3 modules, so a schema-valid module with an error-severity lint is refused instead of promoting; a legacy full module passed with `--policy` now goes through schema validation (issues #156, #165). Warning-severity lints are kept in its output.
- `tvl-parse` exits 2 on an empty, sequence or scalar document instead of exiting 0 with `ok: true`; schema validation stays `tvl-validate`'s job (issue #164).
- `tvl-check-structural --candidate-file` reports an unreadable, malformed or non-mapping candidate or module as a diagnostic with exit 2 (JSON when `--json`), not a traceback (issue #159).
- The VS Code extension derives the linter path only from an exact `tvl-validate` basename and has a machine-scoped `tvl.lint.path` setting for custom validator names; pull-request CI compiles and tests the extension with `TVL_REQUIRE_CLI=1` (issues #160, #166).

- `tvl-validate` and `tvl-lint` report `duplicate_domain_value` for a repeated member in a bare-list `int` or `float` domain and in a tuple component, not only in a `set:` or enum domain.
- `tvl-validate` and `tvl-lint` report `empty_domain` for an `int` range that contains no integer (`[1.2, 1.8]`), and lint every tuple component: an empty `values`/`set` is `empty_domain`, a reversed `range` is `invalid_range_domain`. `tvl-check-structural` no longer meets these inputs after `tvl-validate` accepted them.
- The book walkthrough no longer tells readers to set `execution_mode="edge_analytics"`, which the Traigent SDK removed; it points to `offline=True` with `algorithm="grid"` or `"random"`.
- `check_structural_satisfiable` (Python API) returned `ok: True` for a module with a constraint that did not parse, because the dropped constraint no longer restricted the solve. It now returns `ok: False`, `assignment: None` and the issue codes under `parse_issues`.
- `tvl-config-validate`: a numeric literal past the exact-arithmetic bounds in a structural constraint (for example `x = 1e-401`) raised an exception; it is now reported as `invalid_structural_expression` and the constraint does not pass. Thresholds on numeric enums (`enum[float]` with `{set: [1]}`) compare against the exact literal instead of its binary64 rounding, so `0 <= x < 1.000000000000000001` is satisfiable with `x = 1`.
- The Orientation RAG page copied its YAML snapshot with the reranker weight rounded to two decimals (`0.12345` became `0.12`); it now emits the slider member exactly.
- `tvl-check-structural` on a legacy `tvars: {x: {type: int, min: 0, max: 2}}` mapping treated the integer as a grid of step 1/1000, so `x > 0 and x < 1` was rewritten to `x >= 1 and x <= 999` and a witness outside the domain was accepted. An integer domain without a `resolution` now uses the unit grid, and that expression is UNSAT.
Entries marked **(1.5.0)** fix defects that are also present in the 1.5.0 release. The structural soundness fixes among them can change a reported result, so re-run `tvl-check-structural` on modules checked with 1.5.0.

- Website dependencies (Dependabot alerts 219-221): `ip-address` 10.7.1 to 10.7.4 and `@vitest/mocker` 4.1.11 to 4.1.12 (with its `@vitest/spy`), both patch-level bumps inside the existing override ranges.
- `tvl-compose` accepted an overlay that adds values to a `{set: [...]}` domain: the "values may not be added" check compared bare-list domains only. Both spellings, in any combination, are now checked (the two denote the same set, Definition 3.6). Values compare by meaning, not by text: `-0.0` for `0.0` or `1.0` for `1` in an `enum[float]` is not an added value. Under `enum[str]` a string is its own spelling (`"01"` is not `"1"`); only a numeric or untyped domain treats numeric text as the number.
- `tvl-microsim-bridge` read only the legacy `configuration_space` key, so on a current module it emitted empty defaults, sliders and presets. It now reads the numeric `tvars` (a range's `resolution` becomes the slider step, `tvl.module` the source id); `configuration_space` remains a fallback. Defaults, presets and slider positions land only on members of the finite domain (`{range: [1, 9], resolution: 4}` is `{1, 5, 9}`; a non-uniform `{set: [1, 3, 9]}` adds a `values` list to its slider entry). The Orientation RAG page moves such a slider over the listed members, a range with a very large number of grid points is snapped by exact arithmetic on `a + i*r`, and a member is never rounded off the domain. A range without a `resolution` uses the effective resolution of the formal semantics (1 for `int`, 0.001 for `float`) instead of a sixteenth of the span, and a `set` is classified as uniformly spaced only when its exact decimal gaps are equal (gaps were rounded to nine decimals, so `{set: [0, 1e-10, 3e-10]}` lost its `values` list).
- `tvl-config-validate` / `validate_configuration` rejected grammar-valid structural constraints that the linter and `tvl-check-structural` accept: chained comparisons (`1 <= x <= 5`), `not (...)` / `not(...)` and `x in {...}` (reported as `unsupported_negation`, `illegal_ident` or `constraint_parse_error`). They are now evaluated; text the structural parser also rejects (an empty `in []`, a hyphenated identifier) still fails closed. `x = y` / `x != y` between two TVARs is now a TVAR equality (it was a comparison with the string "y"), and numeric thresholds compare as exact rationals from their source text, so `0 <= x <= 0.999999999999999999` is false for the integer `x = 1`. TVAR equality compares retained lexemes too (`0.100000000000000001` is not `0.100000000000000002`), and the satisfiability encoder uses the exact literal.
- The Definition 8.6 precision-alignment check (`inadequate_precision`) read `str(value)`, so a float written with more digits than binary64 holds (`0.100000000000000001`) looked aligned. It now reads the retained source lexeme, as the rest of the tools do.
- The structural checker typed `int` and `float` as one numeric class, so it decided atoms the linter rejects. It now reports `structural_ill_typed_atom` (undecided) for an equality between an `int` and a `float` TVAR (T-TVarEq has no widening) and for a fractional literal compared with an `int` TVAR (T-Eq/T-Cmp need `n : elem(int)`). An integer-valued literal such as `2.0` is still accepted. Enum element types are the declared ones (`enum[float]` with `[1]` equals `enum[float]` with `[1.0]`, but not `enum[int]`), not inferred from the members. A fractional bound inside an interval (`0 <= x <= 2.5` on an `int` TVAR) stays well-typed (T-Interval needs only `a <= b`); only a direct comparison (`x <= 2.5`, T-Cmp) is refused.
- The structural fallback search (no OR-Tools) enumerated the product of its candidate lists with no budget, so a module with 30 Boolean TVARs and an unsatisfiable constraint never returned. It now evaluates at most 1,000,000 complete assignments; past that without a witness it reports `structural_undecided_without_solver`. The UNSAT-core reduction draws on the same total; when it runs out, the UNSAT result carries no core. The fallback stays an incomplete search, not a decision procedure.
- Integer range `resolution` was ignored: `{range: [0, 4], resolution: 2}` on an `int` TVAR admitted 1 and 3. The domain is now `{a + i*r}` (Definition 3.6) in membership, the structural checker (CP-SAT and fallback) and witnesses. Semantics §2.4 and Definition 3.6 define the grid `a + i*r` for any positive `r`; what is open is only whether the non-integer grid points of a fractional `resolution` on an `int` range are ill-typed, so that case is unchanged (unit grid) pending an owner decision.
- **(1.5.0)** False UNSAT on strict float comparisons: the strict bound was applied twice, so a satisfiable module such as `t > 0.5`, `t < 0.7` on `{range: [0, 1], resolution: 0.1}` was reported UNSAT. Strict and non-strict bounds are now computed exactly on the grid.
- **(1.5.0)** False SAT from a resolution that does not divide the range: the checker searched a finer grid than the declared one, so `{range: [0, 1], resolution: 0.3}` with `t >= 0.95` was reported SAT with `t = 1.0`, which is not on the grid `{0, 0.3, 0.6, 0.9}`. Witnesses could also be off-grid when the range did not start at 0.
- **(1.5.0)** Every CP-SAT status other than a solution was treated as UNSAT. Only `INFEASIBLE` now proves UNSAT; any other status is `structural_solver_inconclusive`.
- **(1.5.0)** Without OR-Tools, the fallback search could report UNSAT for a satisfiable module (for example `x > 0.3`, `x < 0.31` on a float range). It now reports UNSAT only after trying every value, and otherwise `structural_undecided_without_solver`.
- **(1.5.0)** Range endpoints and numeric literals were compared as binary64 floats. So `e = 0.100000000000000001` was reported SAT for an enum holding only `0.1`, and `n > 1.5`, `n <= 2` on an `int` range was reported UNSAT. Both are now read exactly from their source text and decided exactly.
- **(1.5.0)** Tuple grids were built by rounding to 12 decimals and by rounding the step count, which could add a point past the upper bound. Tuple grids now follow Definition 3.6 exactly, and the 10,000-value product limit is checked as each axis is added: a range axis that would pass the limit is refused before its values are built, and the full product is never built past the limit.
- **(1.5.0)** Denial of service on loading: merge keys (`<<`) that double at each level, and float literals with a huge exponent such as `1.0e-99999999`, made every tool hang. Both are now rejected quickly by the loading limits above.
- **(1.5.0)** Duplicate YAML mapping keys were accepted silently (the last value won). They are now rejected as `duplicate_key`, including keys repeated inside a mapping used as a merge source.
- **(1.5.0)** Very small resolutions could raise `OverflowError`, and `in` sets and negated intervals could expand without a limit; the expansion is now bounded (`structural_expansion_too_large`).
- **(1.5.0)** Negated strict intervals dropped their endpoints: `not (0 < x < 1)` on `{range: [0, 1], resolution: 0.5}` was reported UNSAT, though `x = 0` and `x = 1` satisfy it.
- **(1.5.0)** `tvl-compile-runtime`: the local artefact carried every token-map entry, not only the entries the contract uses (`token_map_digest` still covers the whole map), and inputs were read before the schema and lint checks ran (RFC 0003 §11.4.4, §11.4.6, §11.5).
- **(1.5.0)** A gate check with zero trials returned `Reject`; it now returns `Error` with `zero_trials` (see Added).
- **(1.5.0)** `tvl-check-operational` rejected `max_spend_usd: 0` (see Changed).
- Tuple equality between TVARs now checks arity and component types (formal semantics §4.7).
- **(1.5.0)** `tvl-check-structural` read a reversed range such as `{range: [5, 1]}` as an empty domain and reported UNSAT. The range is malformed (§2.4) and is now refused; `tvl-validate` reports it as `invalid_range_domain`, as before.
- **(1.5.0)** Equality between two TVARs now follows T-TVarEq exactly: both sides need the same element type, with no numeric widening. `tvl-validate` now rejects `int_var = float_var` and `enum[str]` against `enum[int]` as `constraint_type_mismatch`, and accepts `int_var = enum_int_var`, which it used to reject. Tuple TVARs need the same component types (T-TupleVarEq). `tvl-check-structural` still decides `int_var = float_var` (`docs/reference/error-codes.md`, `structural_ill_typed_atom`).
- **(1.5.0)** `inadequate_precision` follows Definition 8.6: it warns when some value `v` of a float domain has `v·P` not an integer, read from the exact decimal written. It used to warn only when two values collided after rounding, or when a range resolution was misaligned, so an aligned-looking set such as `[0.0005, 0.5]` with P = 1000 is now reported.
- **(1.5.0)** Banded objectives with zero variance: with `std = 0` the TOST statistics are taken as +∞ or −∞, so a mean strictly inside the band passes and a mean exactly on a band edge is `inconclusive`. Before, every zero-variance result was `inconclusive` (formal semantics Definition 9.6).
- **(1.5.0)** Banded objectives with fewer than 2 observations: a single observation outside the band is `out_of_band` and the gate returns `Reject`, as for any point estimate outside the band (formal semantics §9.5). Before, it was `inconclusive`. An in-band single observation, or none, is still `inconclusive` (`spec/promotion-gate-io.md` §3.4).
- **(1.5.0)** An `int` or `float` TVAR with a bare list domain such as `[1, 2]` was read as an unbounded range, so `a == b` on `a: [1, 2]`, `b: [3, 4]` was reported SAT with `a = 0`, `b = 0`. A bare list of numbers is now a finite set, like `{set: [...]}`. Two follow-ups to the unreleased banded-objective changes above: an `n` that is not a non-negative integer makes a banded objective `inconclusive` instead of evidence, and so does a NaN, negative or infinite `std` when `n >= 2` (with `n < 2` the `std` is not read, so a single observation outside the band is still `out_of_band`); and a `samples` list with one value is the point estimate, even when `n: 1` is also given (it used to fall back to a mean of 0).
- **(1.5.0)** The `runtime_invalid_profile` diagnostic for a `clopper_pearson_exact_v1` monitor whose power bounds `scipy.stats.beta` cannot evaluate no longer repeats the monitor name in its message; the path locates the monitor (RFC 0003 §5.10).

## [1.5.0] - 2026-10-23

TVL 1.5 (RFC 0005, breach persistence and census aggregates) and formal semantics §14 are accepted. Package, citation, `tvl.__version__` and the compiler's default toolchain version report 1.5.0; authored modules using the new constructs declare `tvl_version: "1.5"`. Published to PyPI as `tvl-spec` 1.5.0 on 2026-10-23.

### Added

- RFC 0005 (TVL 1.5): breach persistence (k-of-n finalized windows) on notification rules, and census aggregates (`sum`, `mean`) as `aggregate_bound` requirements. Includes schemas, lints, conformance cases and Lean persistence proofs.
- New projected constructs select contract/local format `/3` and aggregate report format `report/2`; count reports stay `/1`.

### Changed

- The default `toolchain.version` is `"1.5.0"`. A 1.4 module compiled by 1.5.0 differs from 1.4.0 output only in `toolchain.version` and the derived digests; explicitly pinning `toolchain_version="1.4.0"` preserves historical bytes and digests. Consumers pinning toolchain versions must add `"1.5.0"`.

## [1.4.0] - 2026-10-21

TVL 1.4 (RFC 0004, reactive outcomes and notification guards) and formal semantics §13 are accepted. Package, citation, `tvl.__version__` and the compiler's default toolchain version report 1.4.0; authored modules using the new constructs declare `tvl_version: "1.4"`. Projected constructs select `/1` or `/2` as described below. Published to PyPI as `tvl-spec` 1.4.0 on 2026-10-22.

### Added

- RFC 0004 (TVL 1.4): notification-only repair outcome triggers, primary-monitor
  `unknown_for`, and three-valued `only_while`/`unless` guards. Includes response-local references,
  monitor inhibition cycle checks, immutable guard-set/outcome composition, hosted reference
  projection, schema/editor copies, conformance cases and Lean guard proofs. TVL 1.3 diagnostic codes
  and `backend_v1` are unchanged (some messages are reworded).
- Closed RFC 0004 §7.2 under owner ruling A: frozen 1.3.0 `/1` hosted/local schemas and separate `/2` schemas
  for projected 1.4 constructs, selected and validated by format tag, with identical editor copies. Only projected
  outcome triggers, `unknown_for`, or nonempty guards select `/2` and version `"1.4"`; all other declarations use
  `/1` and version `"1.3"`, including authored `"1.4"` declarations. Every input accepted by 1.3.0 retains byte-identical
  canonical artifacts for the same compiler inputs and toolchain version. The new default `toolchain.version`
  is `"1.4.0"`; compared with 1.3.0, only that hosted field, any checked packs' derived `pack_contract_digest`
  values, and local `contract_digest` change. Consumers pinning toolchain versions must add `"1.4.0"`;
  explicitly pinning `toolchain_version="1.3.0"` preserves historical bytes and digests.
  `/1` with 1.4 fields and `/2` without projected 1.4 constructs are refused.
  Success outcomes, pack guards over module monitors, and tracking manual deployment after `deploy: never`
  are recorded as limitations of 1.4.

## [1.3.0] - 2026-10-21

TVL 1.3 (RFC 0003, runtime requirements, monitors and responses) is accepted. Package, citation and `tvl.__version__` report 1.3.0; authored modules keep `tvl_version: "1.3"` and document format tags are unchanged. Not published to a package registry.

### Language (acceptance revision)

- `among` admits only a checker predicate; a metric or exact predicate there is the new lint `runtime_among_not_checker` (RFC 0003 §16.3 question 20). Membership was defined only for checker labels, and the two readings of an exact predicate select opposite populations.
- RFC 0003 states the `u = pl = 0` condition on question 15, the deliberate exclusion of recovery triggers for `deploy`, and the reference limits the environment-label rule to `backend_v1`.

### Security

- Cleared the open dependency and code-scanning findings: the website PDF build server now checks path containment with `path.relative` (a sibling directory such as `dist/public-evil` no longer passes), the website deploy checkout no longer persists credentials, the support-bot evaluator raises an explicit error instead of using `assert`, and the older locked `numpy` releases (2.2.6, 2.4.6) are gone with the Python 3.12 minimum below.

### Fixed

- `tvl-ci-gate` now refuses promotion (`calibration_evidence_unsupported`, exit 2) under every strict-mode calibration trigger of RFC 0001 section 3.6 and RFC 0002 section 5 that the module records, not only an explicit `require_calibration`. The operational-profile trigger of RFC 0001 section 3.6 is not checked, because the gate does not receive the operational profile.
- `tvl-lint` applies the documented default `promotion_policy.alpha` of 0.05 when it is omitted, instead of failing with `invalid_alpha`; explicit `null` or out-of-range values are still rejected.
- Runtime diagnostics printed by the CLI text renderers show their field location once instead of twice.

### Removed

- The website no longer ships the app builder's editor runtime or its source-location attributes, and the unused builder template leftovers (login dialog, maps component, OAuth helper) are gone.

### Added

- RFC 0003 (draft revision): an `optimize` response rule may declare `deploy: never | if_promoted` (default `never`). `if_promoted` declares deploying the candidate as a separate service effect with its own occurrence and approval, effect-time checks (open episode, current contract, `Promote` from the joined promotion gate), hold when unreachable, tighten-only composition, and no effect on episode closure. Lints `response_deploy_without_promotion_monitor` and `runtime_invalid_ladder`; schemas, compiler, conformance cases and the Lean rule model carry the new coordinate.

### Changed

- Python 3.12 or newer is required: `requires-python` is now `>=3.12`. Python 3.10 reached end of life in October 2026, and the fixed `numpy` releases need Python 3.12.
- Contributions are now accepted under the Developer Certificate of Origin sign-off (`DCO`, `Signed-off-by:` on every commit, checked in CI) instead of a contributor license agreement.
- The formal semantics now state that the omitted promotion `adjust` default is `holm`, matching the gate implementation and gate I/O specification.
- The formal semantics mark RFC 0001 as accepted and state that existing core results are preserved while the new constructs remain outside the mechanized proofs.
- The composition reference documents the directory boundary for overlay `extends`: relative paths, resolved against the containing overlay, must stay inside the directory of the overlay passed to `tvl-compose`, including across chained overlays and symlinks.
- RFC 0003 distinguishes `approval: none` event authority (`notify`) from the effect checks of remote service effects and the local guards of section 7.5, and limits the `min_samples` closure claim to windows of exactly that size.

- Revised the promotion decision contract so failure to establish non-inferiority returns `NoDecision`; `Reject` now requires demonstrated inferiority, a failed chance constraint, or an observed point estimate outside a hard band.
- Added `p_value_inferior`, `adjusted_p_inferior`, and `any_band_out_of_band` to promotion evidence.
- Made unsupported strict-calibration evidence and measurement/module identity mismatches promotion-readiness failures.
- Advanced the Promotion Gate I/O document to draft version 1.1 for review of these observable contract changes.
- Before TVL 1.3 was accepted, package, citation, and `tvl.__version__` metadata were raised to language version 1.2.0 (the 1.1 and 1.2 extensions below were already in the schema, validators, and examples); this release reports 1.3.0.
- Documented every diagnostic emitted by `tvl.lints` in `docs/reference/error-codes.md`, including the codes for `cvars`, `policies`, `require_calibration`, and `composites`.
- Installation instructions now describe installing from a clone of this repository; the package is not published to a registry.

### Added

- The website has a short "TVL 1.3 (draft)" page (`/tvl-1-3`) linking RFC 0003, the guide and the runtime-1.3 examples; the home page book blurb now says 13 chapters.

- Community health files: a rewritten contributing guide, security policy and Contributor Covenant code of conduct, governance, maintainers and support documents, issue forms and a pull request template, an RFC process with an RFC template, code owners, Dependabot configuration, and a `NOTICE` file.
- README status badges and a short example that validates and lints a module.

### TVL 1.3

TVL 1.3 is a conservative extension of 1.2 (draft notes below; accepted in 1.3.0): a module without the new blocks is read exactly as before, and no 1.1 or 1.2 document gains a diagnostic.

TVL 1.3 adds language only. TVL defines what each requirement, monitor and response means and what each verdict promises, and its tools check, compose and compile these declarations. It evaluates no runtime evidence and executes no response: runtime verdicts come from an evaluator outside TVL (RFC 0003 §3.5). The only verdicts a TVL tool computes are those of the release gate, for promotion monitors whose counts contain no unresolved or unplaceable units.

#### Added

- Three optional module blocks, `requirements`, `monitors` and `responses`, and a separate `tvl_pack` document for organisation floors. A module that uses any of them, and every pack, declares `tvl_version: "1.3"` (a string).
- Four sealed requirement kinds: `rate_bound`, `zero_tolerance`, `recovery_time` and `evidence_liveness`.
- Seven unit predicates: numeric `metric`, `checker` labels, and the event patterns `absence`, `bounded_existence`, `precedence`, `bounded_response` and `protocol`.
- Monitors for promotion (before release, on the evaluation set) and runtime (production) evidence, with tumbling windows, `clopper_pearson_rational_v2` and `exact_count_v1` decisions, episodes, burn monitors, sampling modes, and the frozen `backend_v1` profile.
- Runtime verdicts `MET`, `BREACHED` and `UNKNOWN(reason)`; absence of evidence is never `MET`.
- A sealed response ladder: `notify`, `open_next_step`, `optimize`, `rollback`, `throttle`, `degrade`, `suspend`, `block_action` and `halt_unit`, with `none`, `standing` and `human` approvals.
- JSON Schemas: `tvl-pack.schema.json`, `tvl-runtime-contract.schema.json`, `tvl-runtime-local.schema.json` and `tvl-runtime-report.schema.json`; `tvl.schema.json` gains the three optional root properties; `tvl-measurement.schema.json` gains `monitor_outcomes`.
- A `tvl-compile-runtime` command that turns a module or pack, a token map and an optional checker registry into `runtime-contract.json` and `runtime-local.json`.
- `tvl-compose --pack` (organisation floors that can only be tightened) and `--meet`, and the same tighten-only rule for overlays over the three blocks.
- `tvl-ci-gate` joins promotion monitors with the existing promotion decision (`MET` passes, `BREACHED` is `Reject`, `UNKNOWN` is `NoDecision`) when a module declares them, and `tvl-measure-validate` reads `monitor_outcomes` from measurement bundles; a missing count is the new readiness issue `missing_monitor_counts`.
- TVL 1.3 lints and diagnostic codes (see the error code catalog), including `runtime_liveness_missing`, `runtime_met_unreachable_at_min_samples`, `closure_unreachable` and `recovery_deadline_impossible`.
- `unsupported_construct` for tools that meet a 1.3 construct they do not implement; they refuse instead of ignoring it.
- 23 example modules and packs in `spec/examples/runtime-1.3/`.
- Documentation: the guide *Requirements, Monitors and Responses*, a TVL 1.3 section in the language reference, TVL 1.3 entries in the error code catalog, and book chapter 6 *Requirements in Production*.

#### Changed

- `tvl-validate` and `tvl-lint` treat a root mapping with `pack` and without `tvl` as a `tvl_pack`.
- `tvl-check-structural`, `tvl-check-operational` and `tvl-config-validate` ignore the three runtime blocks in a module and refuse a pack with `unsupported_construct`; `tvl-ci-gate --policy` refuses any runtime block.

#### Not in 1.3

Sliding windows, anytime-valid sequential tests, per-user or cross-unit state, conditions on event arguments, boolean combinations of predicates, and routing of notifications. See *What TVL 1.3 cannot express* in the guide.

## [1.2.0] - 2026-06-06

Date is when RFC 0002 (`formalization/rfc-0002-composite-knobs.md`) and its validators landed on `main`.

### Added

- `composites` block: named, sealed composite knobs with three structural constructors (`cascade`, `ensemble`, `loop`), closed under nesting. A composite is a namespace and expansion unit; it never binds a value and never enters the configuration space or the dominance relation.
- Composite cascade gates (`margin_below`, `signal_below`), ensemble aggregation (`majority_vote`, `judge_max`) with optional acceptance on `vote_margin` or `vote_agreement`, and loop stop rules (`signal_accept`, `external_accept`, `exhausted`).
- A curated pattern catalog (`binary_cascade`, `n_cascade`, `self_consistency`, `best_of_n`, `self_debug`, `self_refine`) whose patterns expand deterministically into the algebra and carry closed, content-free provenance.
- `signal_inputs` as a freshness-context extension key for `promotion_policy.require_calibration`, so signal inputs used by composite gates and stops are bound into calibration freshness.
- Composite-specific lint codes (see `docs/reference/error-codes.md`), JSON Schema definitions, EBNF productions, example fixtures under `spec/examples/validation-phase7-composites/`, and a model-checking suite under `tests/model_checking/`.

### Compatibility

- Conservative extension of 1.1: a module with no `composites` block parses and validates exactly as it does under 1.1.

## [1.1.0] - 2026-06-05

Date is when RFC 0001 (`formalization/rfc-0001-knob-bindings-cvars-policies.md`) and its validators landed on `main`.

### Added

- The one-knob model: every configuration variable has exactly one typed binding (tuned, fixed, or calibrated).
- `cvars` block: calibrated variables that are governed but not searched. A CVAR declares its calibration source, signal, calibrator, and the TVARs it depends on, and never enters the optimizer search space or structural SAT.
- `policies` block: named operational policies; the first strategy is `cascade`, with `margin_below` gates whose thresholds reference CVARs.
- `promotion_policy.require_calibration`: a strict evidence mode in which certificate freshness is validated against a hash-covered calibration context.
- One shared declaration namespace for TVARs, CVARs, and policies, with prefix-collision diagnostics (a warning in modules that use no 1.1 construct, an error otherwise) and optional ownership `scope` (`node`, `agent`, `workflow`).
- New lint codes (see `docs/reference/error-codes.md`), JSON Schema definitions, EBNF productions, and example fixtures under `spec/examples/validation-phase6-cvars/`.

### Changed

- Clarified the claim scope of calibration certificates: they are per-variable procedural claims about the declared fit and its freshness, not configuration-level guarantees on metrics.

### Compatibility

- Conservative extension of 1.0: a module that uses none of `cvars`, `policies`, `require_calibration`, or `scope` validates as it did under 1.0.

## [1.0.0] - 2026-02-01

### Added

#### Formal Semantics (Version 1.0)

- Complete formal mathematical foundations document
- Type soundness theorem with proof
- SMT encoding soundness with direction-aware rounding
- Three-layer promotion semantics (validity → acceptability → dominance)
- ε-Pareto dominance with statistical testing
- TOST equivalence testing for banded objectives
- Clopper-Pearson exact intervals for chance constraints

#### Multiple Testing Adjustment

- Benjamini-Hochberg FDR control (`adjust: BH`)
- Holm FWER control (`adjust: holm`)
- Bonferroni FWER control (`adjust: bonferroni`)

#### Open Source Release Preparation

- Apache 2.0 license for code, schemas, validators, CLI tools, editor support, tests, and examples
- CC-BY-4.0 license for authored documentation and formalization notes (see `LICENSE-content`)
- Updated CITATION.cff with proper metadata
- VS Code extension (version 0.1.0 in `vscode-tvl/package.json`; it is not versioned with the language)

### Changed

- Version bump from 0.9 to 1.0 across all language-versioned artifacts (the VS Code extension keeps its own version)
- Development status upgraded to "Production/Stable"
- Repository URL updated to the Traigent organization (`https://github.com/Traigent/tvl`)

### Fixed

- Consistent versioning across all language-versioned components
- Added `__version__` to Python SDK for programmatic access

---

## [0.9.0] - 2025-01-26 (date from pre-public history; not verifiable in this repository)

> This entry predates the public repository (its first commit is dated 2026-04-13). The release date and the test count below come from the earlier private history and cannot be checked against this repository.

### Added

#### Type System

- **Base types**: `bool`, `int`, `float` with explicit domains
- **Compound types**: `enum[str]`, `enum[int]`, `enum[float]` for finite discrete sets
- **Product types**: `tuple[T1, T2, ...]` with Cartesian product semantics
- **Callable types**: `callable[ProtoId]` for protocol-defined functions with lazy resolution

#### Domain Specifications

- Explicit enumeration: `domain: [val1, val2, ...]`
- Numeric ranges: `domain: { range: [min, max], resolution: step }`
- Set wrapper: `domain: { set: [...] }` for metadata attachment
- Registry references: `domain: { registry: name, filter: expr }` for dynamic resolution

#### Constraint Language

- **Structural constraints**: Typed DNF compiled to quantifier-free linear integer arithmetic (QF_LIA), with float domains scaled to integers
- Atoms: equality (`=`, `!=`), comparison (`<`, `<=`, `>`, `>=`), intervals, set membership (`in`)
- Logical connectives: `and`, `or`, `not`, implication (`=>`)
- TVAR-to-TVAR equality comparisons with type checking
- **Derived constraints**: Linear arithmetic over environment symbols (not TVARs)

#### Objectives

- Standard objectives with `direction: maximize | minimize`
- Optional `metric_ref` identifiers for binding objectives to evaluator metric contracts
- **Banded objectives**: Target ranges with TOST equivalence testing
  - Range form: `target: [low, high]`
  - Center/tolerance form: `target: { center: num, tol: num }`

#### Promotion Policy

- `epsilon_pareto` dominance relation
- Per-objective `min_effect` thresholds (formerly epsilon)
- Benjamini-Hochberg adjustment (`adjust: BH`)
- **Chance constraints**: Probabilistic bounds with confidence levels
- **Tie breakers**: `min`, `max`, `min_abs_deviation`, `custom`

#### Exploration

- Strategy types: `random`, `grid`, `tpe`, `cmaes`, `nsga2`, `custom`
- Budget controls: `max_trials`, `max_spend_usd`, `max_wallclock_s`
- Parallelism configuration
- Convergence criteria: `hypervolume_improvement` with window/threshold

#### CLI Tools

- `tvl-parse` — Parse YAML to JSON AST
- `tvl-lint` — Semantic lint checks with 40+ error codes
- `tvl-validate` — JSON Schema + normative lints combined
- `tvl-check-structural` — SAT satisfiability check with UNSAT core extraction
- `tvl-check-operational` — Operational feasibility verification
- `tvl-config-validate` — Validate configuration against module
- `tvl-measure-validate` — Validate measurement bundles
- `tvl-ci-gate` — CI promotion gate dry-run (paired tests with epsilon and BH)
- `tvl-compose` — Flatten overlay files into valid TVL 0.9 modules
- `tvl-microsim-bridge` — Simulation bridge for testing

#### Documentation

- Comprehensive error code catalog (40+ codes with remediation guidance)
- Language reference with type system specification
- Constraint language reference
- Getting started guide
- Example walkthroughs

#### Infrastructure

- JSON Schema: `tvl.schema.json`
- EBNF Grammar: `tvl.ebnf`
- Configuration schema: `tvl-configuration.schema.json`
- Measurement schema: `tvl-measurement.schema.json`
- GitHub Actions CI pipeline
- 69 unit tests (count from pre-public history; not verifiable in this repository) covering type system, constraints, and promotion policy

### Fixed

- `exploration` section is now correctly optional (lint no longer requires it)

### Notes

- Spec targets TVL 0.9; expect minor refinements before 1.0
- Registry-backed domains are defined but linting support is limited
- `tvl-ci-gate` provides dry-run functionality; full implementation pending integration with an external optimizer
