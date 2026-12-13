# RFC 0013 — Requirements and Realizations: a limit on an Evaluator check, what implements it, and the examples that test it

| | |
|---|---|
| **Status** | **Accepted** 2026-12-07 (TVL 1.8.0) |
| **Target language version** | TVL 1.8 (conservative extension of 1.7; the number is confirmed in review, because draft RFCs 0011 and 0012 already use 1.7) |
| **Tracking** | to be linked when a pull request exists |
| **Builds on** | RFC 0003 (Accepted: requirements, promotion monitors on `evaluation_set`, the gate table of §6.11); RFC 0005 (Accepted: `aggregate_bound`); draft RFC 0008 (holdout declaration; not accepted, not on `main`) |
| **Companion** | `formalization/tvl-formal-semantics.md` §12.7 (promotion monitors), new definitions in §4 below |
| **Conformance** | `conformance/cases/runtime/realizations/*.yml`, `conformance/cases/runtime/promotion/realization-*.yml` (§5) |

Existing-text handles are repository paths at `origin/main` commit `58bfbf60113f52744b1f1997b621c5e402d41d5b`.
Short names: `R3` = `formalization/rfc-0003-runtime-requirements-monitors-responses.md`;
`L` = `docs/reference/language.md`; `P` = `python/tvl/lints.py`; `J` = `spec/grammar/tvl.schema.json`;
`E14` = `spec/examples/runtime-1.3/14-release-gate-on-eval-set.tvl.yml`. A handle such as `L:778` is reproducible with
`git show <commit>:<path> | nl -ba`. `R8` is the draft RFC 0008 on branch `origin/rfc/0008-0010-holdout-weights-budgets`
(`formalization/rfc-0008-holdout-declaration.md`); its text is not on `main`.

## 1. Motivation

A module can already say "at most 5 % of evaluation-set answers may fail checker C". It writes a `rate_bound`
requirement whose `violation` is a checker predicate and adds a promotion monitor with `evidence: {source: evaluation_set}`
(`E14`, requirement `grounded_answers`; `L:777`, `L:887`). Six things it cannot say.

1. **No failed check at all.** `zero_tolerance` takes only an exact pattern (`L:778`, `L:796`, lint
   `runtime_zero_tolerance_inexact` at `P:3973`). `rate_bound` needs 0 < `max_rate` < 1 (`L:750`, `P:4475`). So "no example may
   fail checker C" has no form.
2. **A cost or latency ceiling judged at promotion.** `aggregate_bound` monitors are runtime census monitors only; the
   text says "there is no aggregate promotion monitor" (`L:1241-1246`).
3. **A requirement that is reported but does not block promotion.** Every promotion monitor joins the gate (`L:453-461`).
4. **Which part of the agent is meant to make a requirement hold.** Nothing in a module links a Requirement to a Variable
   or to code.
5. **How many examples test it, in each partition.** The module does not count them.
6. **Whether that number is enough for the declared decision method to ever answer MET.** With few examples even a perfect
   score cannot show a limit holds at the declared confidence (§2.6).

The result: a Requirement can sit in a module with nothing implementing it, no example exercising it, or too few examples
for its monitor to reach MET, and no tool says so. The release gate then returns `NoDecision` late, after the evidence has
been collected, instead of the module being refused early.

This RFC adds three small extensions to requirements (§2.2), four counts on the Evaluation set (§2.3), and a new top-level
section `realizations` (§2.4). A Requirement is **realized** when it has the parts that apply to its limit form: an implementation component,
a testing component and a checker (§2.1). A static rule (§2.5) and one evidence rule (§2.6) say when that holds, from the module alone.

## 2. Design

### 2.1 The three parts of a Realization

A **Requirement** is a limit on an Evaluator check or on a Metric (the `requirements` entries of RFC 0003 and RFC 0005).
A **Realization** is its own entry in a new section. It states the parts that make one Requirement hold and be tested.
A Requirement is realized only when it has every part that applies to it (table below):

- an **implementation component**: what in the agent is meant to make it hold. It is one or more Variables (a `tvars` or
  `cvars` name) or code identifiers;
- a **testing component**: k examples of the Evaluation set, counted per partition, **tuning** and **Holdout**;
- a **checker**: the Evaluator check that decides each example (for a Metric-limited Requirement, the metered Metric).

There is exactly one Realization per Requirement that needs one. Which parts apply depends on the limit form, so that no
part is silently absent:

| Requirement | Implementation | Testing component | Checker |
|---|---|---|---|
| checker-based `rate_bound` or `zero_tolerance` | required | required (tuning and Holdout counts) | the checker of the `violation` predicate |
| `zero_tolerance` with an exact pattern; `rate_bound` with a `metric` predicate | required | required | not applicable: the predicate itself decides each example (the report prints `predicate`) |
| `aggregate_bound` | required | empty by rule: every unit of the gate set is metered | the metered Metric `aggregate.metric`, stated by the requirement; the Realization does not restate it (the report prints the metric name) |
| no promotion-phase monitor (`recovery_time`, `evidence_liveness`, runtime-only monitors) | no Realization required | none | none |

A Realization written for such a requirement is allowed; its references are checked (§2.5) and `examples` is optional.

### 2.2 Three extensions to `RequirementDecl`

All three need `tvl_version: "1.8"` (§3).

**(1) `zero_tolerance` with a checker.** `violation` may be a checker predicate `{checker, label_in}`, when every monitor of
the requirement has `evidence.source` in {`evaluation_set`, `customer_side`}. The gate meaning is unchanged: row 1 of `R3:967-974` applies first (any unresolved or unplaceable unit is
`UNKNOWN(engine_required)`), then rows 2, 3, 4 and 5 (complete is required, else `UNKNOWN(incomplete)`; k ≥ 1 is
`BREACHED`; n below `min_samples` is `UNKNOWN(insufficient)`; else `MET`). This states "safety: no failed check". The existing source table already limits `zero_tolerance` to these two
sources (`L:887`); the new lint `runtime_zero_tolerance_checker_source` (error) gives that case its own code when a monitor
of such a requirement has another source. The lint `runtime_zero_tolerance_inexact` (`P:3973`) keeps firing for a `metric`
predicate under `zero_tolerance`, and for a checker predicate in a module below 1.8 (`declared_version_below_constructs`).

**(2) `aggregate_bound` at promotion.** An `aggregate_bound` requirement may have a promotion-phase monitor with
`evidence: {source: evaluation_set}` and `decision: {method: exact_aggregate_v1}`. The observed universe is the gate set
(the Holdout when declared). `aggregate.source_digest` stays required (`L:1233-1240`; open question 3). The Metric
registry (`cost_usd`, `score`; `L:1232`) gains `latency_ms`. The outcome arrives in the candidate bundle under `monitor_outcomes.<monitor name>` as
`{n: <integer units>, sum: "<exact decimal string>", complete: <boolean>}` (proposed shape). Evaluation: `complete` not
true is `UNKNOWN(incomplete)`; complete with `n` = 0 is `UNKNOWN(insufficient)`; both map to `NoDecision`. Otherwise `op: sum`
compares `sum` with the bound, and `op: mean` compares `sum` with `bound * n`, in exact rational arithmetic and with no
division (`L:1263-1264`). A value that breaks the numeric encoding or the precision limits gives the existing
`UNKNOWN(aggregate_precision_limit)` (`L:1265-1267`), not a conversion error. A meeting aggregate is `MET`; otherwise
`BREACHED`. The change to the measurement schema (`spec/grammar/tvl-measurement.schema.json`) ships with the
implementation, not here. This states "cost or latency at most x" at promotion. The rule at
`L:1243` that forbids a promotion aggregate monitor and the conformance case `aggregate-deploy-if-promoted.yml` change
with it.

**(3) `blocks_promotion`.** A new optional boolean on every requirement, default `true` (today's meaning). When `false`,
the requirement's promotion monitors are evaluated and reported, and are left out of the promotion join. Runtime monitors
are unaffected.

**Mapping table.** The kind of a Requirement in the concept is not a new TVL field. The limit form already decides the
rules, and a second "kind" beside `kind` would give one word two senses.

| Concept | Limit form |
|---|---|
| accuracy "at least x" | `rate_bound`, checker `violation`, `max_rate = 1 - x` |
| safety "no failed check" (exactly 1.0) | `zero_tolerance`, checker `violation` |
| safety "at most x % fail" | `rate_bound` |
| cost or latency "at most x" | `aggregate_bound` with `bound.lte` |

"Exactly x" for x below 1 and "at most x" on an accuracy check are not statable and stay out by design (§6).
The runtime kinds `recovery_time` and `evidence_liveness`, and runtime-phase monitors, keep their meaning. A Realization is
required only for requirements that have a promotion-phase monitor (§2.5).

### 2.3 Evaluation set: partitions, counts, sealed, version

This RFC adopts the shape of `R8` unchanged: `evaluation_set.dataset` is the tuning set, and
`evaluation_set.holdout` with `{dataset, seed, digest}` is the gate set. The roles are `tuning` and `holdout`. It adds four
keys:

| Key | Type | Meaning |
|---|---|---|
| `evaluation_set.version` | integer ≥ 0 | the Evaluation set version at which the counts below were taken |
| `evaluation_set.examples` | integer ≥ 0 | number of tuning examples |
| `evaluation_set.holdout.examples` | integer ≥ 0 | number of Holdout examples |
| `evaluation_set.holdout.sealed` | boolean, default `false` | the Holdout was fixed before any search, and no search observation came from it |

If RFC 0008 is accepted first, this RFC adds only these four keys. If not, this RFC carries the `holdout` declaration of
`R8` §2.1 and its gate rules (`R8` §2.4, §2.5) with it, unchanged. A promotion monitor with `sealed` false or absent is the
warning `holdout_not_sealed`. When no `holdout` is declared, `R8` keeps one set with no role check, and that stays true for modules without
Realizations. This RFC is stricter on purpose for the realized rule: in a 1.8 module, a requirement with a promotion
monitor is realized only if `evaluation_set.holdout` is declared. If not, the diagnostic is
`realization_holdout_not_declared` (§2.5) with `missing_part=examples`. The gate behaves as in `R8` otherwise.

**Identifiers only.** In a 1.8 module, `evaluation_set.dataset` and `evaluation_set.holdout.dataset` must be an
identifier or URI with no whitespace, matching `^[A-Za-z0-9._:/@+-]{1,256}$`; otherwise the error is
`evaluation_set_dataset_not_identifier`. This is a lint and not a schema rule, because the key exists in older versions
with a free string. It is stricter than `R8` on purpose: `R8` asks for a non-empty string and calls it an identifier or URI
without checking. **Absent counts.** An absent `examples.tuning`, `examples.holdout`, `evaluation_set.examples` or `holdout.examples` is read
as 0 for the realized rule. `realization_examples_exceed_partition` fires only when the partition total is present. Example ids never appear in a module. The tags from example to requirement live in the Evaluation set itself. An example
may be tagged for more than one requirement, so per-requirement counts may add up to more than the partition total.

### 2.4 The `realizations` section

```yaml
realizations:
  - name: R4_realization            # RuntimeIdent
    requirement: R4                 # must name a requirements[] entry; at most one realization per requirement
    status: confirmed               # confirmed | stale
    implementation:                 # one or more
      - variable: prompt_variant    # dotted ident; must resolve to a tvars or cvars name
      - code: agent.redact_secrets  # dotted code identifier; opaque to TVL
    checker: "customer:M4"          # must equal the checker in the requirement's violation predicate
    examples: { tuning: 22, holdout: 12 }   # tagged examples per partition, counted at evaluation_set.version
```

The entry is a closed object. The schema requires only `name` and `requirement`. Everything else is checked by lints, so
that an empty or missing list reaches the lint and the report can name the missing part. This is the repository's usual
split between shape and lint (see `RequirementDecl`, `J:900`).

- `status: stale` means something the entry points at changed since a person confirmed it. A stale Realization does not
  count. An absent `status` is read as `stale`. TVL does not detect staleness; the authoring tool sets it (§2.8).
- For an `aggregate_bound` requirement, `checker` and `examples` must be absent. The metered Metric is `aggregate.metric`.
  Its Realization needs only `implementation`, typically a `variable`.
- An `implementation` entry has exactly one of `variable` or `code`. A `variable` is a dotted identifier that must resolve
  to a name in `tvars` or `cvars`. A `code` value must match the dotted identifier pattern of `L:749` `code_ident`
  (`^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$`, at most 128 characters); anything else is
  `realization_invalid_code_ident`. This keeps free text out of the module. An entry with both keys, or with neither, is
  `runtime_invalid_profile`, and an entry with neither counts as no implementation.
- `name` is a runtime identifier. Realization names are their own namespace: requirement, monitor and response names are
  already three separate namespaces (`L:736-738`), so a Realization name may equal one of those. A duplicate Realization
  name is `realization_duplicate_name`; a Realization name equal to a tvar, cvar, policy or composite name is the existing
  `runtime_name_collision` (`L:738`).
- `checker`, when present, is a catalogue id or `customer:<ident>` (`L:796`); anything else is
  `realization_invalid_checker`.
- A TVL file carries identifiers, counts and enums only: never prompt text, example text or free-text names. Every new
  string field has one bound: `name` and `requirement` are runtime identifiers and `status` is an enum (schema);
  `implementation[].variable` matches the dotted identifier pattern and must resolve (`realization_unknown_variable`);
  `implementation[].code` matches `code_ident` (`realization_invalid_code_ident`); `checker` is a checker id
  (`realization_invalid_checker`); the two `dataset` keys match the pattern of §2.3 (`evaluation_set_dataset_not_identifier`).

### 2.5 When is a Requirement realized (static rule)

For every requirement with at least one promotion-phase monitor, in a module that declares `tvl_version: "1.8"`:
the Requirement is **realized** iff exactly one Realization names it, its `status` is `confirmed`, `evaluation_set.holdout`
is declared, and none of the parts that apply (§2.1) is missing or short. The closed enum of parts is `implementation`,
`checker`, `examples`. For a checker-based requirement the checker is required. For `zero_tolerance` with an exact pattern,
and for a `rate_bound` with a `metric` predicate, no checker applies and `checker` must be absent. For `aggregate_bound`
the requirement states the Metric. Examples are required for every requirement except `aggregate_bound`.

| Code | Sev | Condition |
|---|---|---|
| `requirement_not_realized` | E/I | no Realization names the requirement, or its Realization is stale; the message names the requirement and the missing parts |
| `realization_missing_implementation` | E/I | `implementation` absent, empty, or with no valid reference (§4) |
| `realization_missing_checker` | E | `checker` absent on a checker-based requirement |
| `realization_checker_mismatch` | E | `checker` differs from the checker of the requirement's `violation` predicate, or is present where the predicate has none |
| `realization_too_few_examples` | E/I | Holdout count is below the minimum of §2.6; the message names `have`, `minimum`, the partition and the monitor that sets the minimum |
| `realization_minimum_not_computable` | E | the exact minimum of §2.6 cannot be decided within the documented work limit (a power comparison above 2^27 bits, needed only when n* lies within 1e-20 of an integer); no number is guessed |
| `realization_no_tuning_examples` | E/I | tuning count is 0 or absent |
| `realization_holdout_not_declared` | E/I | a requirement with a promotion monitor in a 1.8 module and no `evaluation_set.holdout`; `missing_part=examples` |
| `realization_min_samples_required` | E/I | a `zero_tolerance` promotion monitor has no explicit `decision.min_samples` (§2.6) |
| `checker_not_realized` | E | a checker of the inventory (below) is named by no Realization |
| `realization_unknown_requirement` | E | `requirement` names no `requirements[]` entry |
| `realization_duplicate` | E | two Realizations name one requirement |
| `realization_duplicate_name` | E | two Realizations share a `name` |
| `realization_unknown_variable` | E | a `variable` resolves to no `tvars` or `cvars` name |
| `realization_invalid_code_ident` | E | a `code` value is not a dotted identifier |
| `realization_invalid_checker` | E | `checker` is not a catalogue id or `customer:<ident>` (`L:796`) |
| `realization_examples_exceed_partition` | E | a count is above its partition's `examples` (only when that total is present) |
| `realization_unexpected_examples` | E | `examples` or `checker` on an `aggregate_bound` requirement |
| `evaluation_set_dataset_not_identifier` | E | a `dataset` key of a 1.8 module does not match the pattern of §2.3 |
| `runtime_zero_tolerance_checker_source` | E | a monitor of a checker-based `zero_tolerance` requirement has another evidence source (§2.2) |
| `holdout_not_sealed` | W | a promotion monitor is present and `holdout.sealed` is not `true` |
| `declared_version_below_constructs` | E | a 1.8 construct and `tvl_version` below `"1.8"` (existing code, `P:3737-3762`) |
| `realization_count_mismatch` | readiness | at the gate, `n` of a promotion monitor does not fit the Holdout count (§2.7) |

**Severity.** The rows marked E/I (error or `info`) are errors when the requirement has `blocks_promotion` true (the default) and `info` findings
when it is false. `tvl-validate` refuses a module on any finding that is not `info`, so "reported, not refused" needs `info`, not `warning`. The three checker rows (`realization_missing_checker`, `realization_checker_mismatch`,
`checker_not_realized`) are errors whatever `blocks_promotion` says, because a missing or wrong checker means the limit
would be judged on the wrong check. The **checker inventory** is every checker id that appears in the `violation` predicate
of a requirement that has a promotion-phase monitor, in a 1.8 module. A checker used only in `among` selects the population
and does not decide the limit, so it is outside the inventory. Shape and reference errors (unknown requirement, duplicates,
unknown variable, invalid identifier or checker, exceeds, unexpected examples) are always errors.

Every diagnostic carries the requirement name and a `missing_part` list over the closed enum, so a machine can list them.
For a stale Realization the list is empty and the message says `stale`. `checker_not_realized` overlaps
`requirement_not_realized` when a requirement has no Realization at all; it is kept so that a checker is reported by its
own id. A Realization for a requirement without a promotion-phase monitor gets the reference checks only (unknown
requirement, duplicates, unknown variable, invalid code or checker, exceeds partition), not the realized rule.

**Report.** `tvl-lint --realizations <module>` prints one row per requirement: name, limit form, `blocks_promotion`,
Realization name or `-`, implementation count, checker, tuning and Holdout counts, the minimum of §2.6, a state, and the
missing part. The checker column holds the checker id, or `predicate` when the predicate itself decides each example, or
the metric name for `aggregate_bound`. The state is one of `realized`, `not_realized`, `too_few_examples`. A requirement
without a promotion-phase monitor is listed too, with state `-` and missing part `-`: the realized rule is not applied to
it. The exit code is non-zero if any blocking requirement is not `realized`. It reads the TVL file alone (§2.10).

### 2.6 Evidence rule: how large k must be

One rule, derived from the monitor's own decision. There is no second statistic.

**`rate_bound`, promotion monitor, `clopper_pearson_rational_v2`**, confidence c, limit θ = `max_rate`. With k violations
in n examples and u = pl = 0, gate row 7 answers MET iff k < n and P[Bin(n, θ) ≤ k] ≤ 1 − c (`R3:973`). Row 4 needs
n ≥ `min_samples`, which defaults to 1 for promotion monitors (`L:907`, `R3:945`). Row 6 cannot fire at k = 0.
So the best case is k = 0, and MET is reachable iff

    n ≥ max( n*, min_samples ),  where n* is the smallest n with (1 − θ)^n ≤ 1 − c.

The comparison is non-strict, as in row 7. It is computed in exact rational arithmetic. The **minimum k** of a `rate_bound`
monitor is `max(n*, min_samples)`. This is the same inequality as the existing lint `runtime_met_unreachable_at_min_samples`
(`P:5544`, which uses the strict form `(1 − θ)^min_samples > 1 − c` to flag a monitor that cannot reach MET). That lint
applies only to runtime primary `rate_bound` monitors with a window and a horizon (`P:5531-5542`). It does not look at
promotion monitors, and this RFC does not change it. This RFC applies the same test to the Holdout count.

| limit (θ) | c = 0.95 | c = 0.90 | c = 0.80 |
|---|---|---|---|
| 0.80 (θ = 0.20) | 14 | 11 | 8 |
| 0.90 (θ = 0.10) | 29 | 22 | 16 |
| 0.95 (θ = 0.05) | 59 | 45 | 32 |

Plain reading: with fewer examples than this, even a perfect score cannot show the limit holds at the confidence you
declared. The author lowers the minimum only by declaring a lower `confidence`, in the open.

**Several monitors.** A requirement may have several promotion-phase monitors (for example with different confidence, or
with `among`). Its minimum k is the maximum of the per-monitor minimums, and `realization_too_few_examples` names the
monitor that sets it.

**`zero_tolerance` with or without a checker.** The gate has no statistical minimum; it is an exact count (rows 2 to 5).
The monitor must declare `decision.min_samples` explicitly (`realization_min_samples_required`), and the **minimum k** of that
monitor is that value. The report also shows what k clean examples support: a failure rate of at most 1 − (1 − c)^(1/k) at confidence
c. Shown at c = 0.95 as a reporting convention, not a monitor field: k = 8 gives 31 %, k = 12 gives 22 %, k = 22 gives
13 %.

**`aggregate_bound`.** No example minimum; the Metric is metered. Completeness is the rule (§2.2).

**Tuning partition.** Only "at least one tagged example" (`realization_no_tuning_examples`). No TVL decision reads tuning
counts (open question 5).

**Two separate answers.** The realization state is static: `realized`, `not_realized` or `too_few_examples` (the report of
§2.5). The result of a Requirement at promotion comes from the gate:

| Result at promotion | When |
|---|---|
| `met` | its promotion monitor answers MET |
| `not met` | its promotion monitor answers BREACHED |
| `too few examples` | the Holdout count is below the minimum (static), or the monitor answers `UNKNOWN(insufficient)` |
| `NoDecision` with its reason | any other UNKNOWN (`incomplete`, `inconclusive`, `engine_required`, `aggregate_precision_limit`); the reason is not renamed |

The two relate in one direction. A requirement in state `too_few_examples` can never have the result `met`: the count is below
the minimum, so MET cannot be reached (§4). Its result is `too few examples`, or `not met` when the monitor answers
BREACHED. If the monitor answers `UNKNOWN(engine_required)` or `UNKNOWN(incomplete)` (rows 1 and 2 come first), that
reason is printed beside `too few examples` and the gate answer is `NoDecision`. "Too few
examples" is not "not met": it is the static twin of the gate's `UNKNOWN(insufficient)`, the module can already be seen to
be unable to answer MET. The monitor's own answer is still printed beside the result.

**What this replaces.** An approximate Wilson-range rule with per-partition allowances, used by an authoring tool today,
gives smaller minimums (limit 0.90: 10 to 12 examples; limit 1.0: 8 to 12 on the Holdout). Those minimums are below what
the exact test needs, so a module could pass "enough examples" and still never reach MET. §6 discusses adding a named
Wilson method instead.

### 2.7 Promotion

There is no new mechanism. The gate table and the join are unchanged, except that monitors of a requirement with
`blocks_promotion: false` are reported and excluded from the join.

- A blocking requirement that is not realized is a validation error. The module does not validate, so there is no
  promotion-ready evidence for it. `tvl-ci-gate` refuses, in the same class as `missing_monitor_counts` (`R3:956,961`).
- A blocking requirement with too few Holdout examples is a static error. At the gate, n below `min_samples` is
  `UNKNOWN(insufficient)`, and n below the minimum of §2.6 can never be MET, so the answer is `NoDecision` or `Reject`,
  never `Promote`.
- **Bundle binding.** The gate checks the `n` reported for each promotion monitor of a realized requirement against the
  Realization's Holdout count, taken at `evaluation_set.version`. For a requirement without `among`, `n` must equal that
  count. With `among`, the filter can only remove examples, so `n` must be at most the count. Otherwise the readiness
  issue is `realization_count_mismatch`, so a stale count cannot pass.
- **`among` and the minimum.** With `among`, `n` can be below the minimum of §2.6 while the Holdout count is not. This RFC
  adds no gate row for that. The existing rows (`R3:965-974`) give: n below `min_samples` is `UNKNOWN(insufficient)` (row 4),
  which is the result `too few examples`. For a `rate_bound` with n between `min_samples` and n*, MET is unreachable (§4):
  k ≥ 1 may give `BREACHED` (row 6), otherwise `UNKNOWN(inconclusive)` (row 8), which stays `NoDecision` with that
  reason. The gate is `Reject` or `NoDecision`, never `Promote`.
- `chance_constraints` are unchanged and are not the home of Requirements. They reject every non-pass and carry no
  Realization. If both a chance constraint and a promotion monitor exist on one quantity, the existing
  `chance_constraint_shadowed` warning and the join (`R3:1004`, `L:453-461`) apply as before.

**Evidence identity (RFC 0015 §2.3).** From TVL 1.9 the gate also requires each bundle to carry an `evaluation` block
(`dataset`, `seed`, `digest`, `snapshot_id`) that names the Holdout declared here when there is one, and the candidate
bundle a `config_digest`. The block is the producer's declaration, not proof.

### 2.8 What TVL does not check

That the named code identifier exists or does what is claimed; that the checker is accurate; that tagged examples really
exercise the requirement; that the Holdout was never seen. These are claims of whoever confirms the Realization.
TVL also cannot tell an opaque identifier from a descriptive one. The patterns of §2.3 and §2.4 bound the shape of every
new string (no whitespace, no free text), not its meaning: a dataset URI, a checker id or a code identifier can still be
a telling name. Keeping such names opaque is an obligation of the author and of the authoring tool. Where a module leaves
the author's side, the hosted checker form (`customer:` followed by 64 hexadecimal digits, `L:1151`) and a dataset digest
are the forms to use. Staleness
is set by the authoring tool, not detected by TVL.

### 2.9 Schema changes

Diff against `J` (the copies in `vscode-tvl/schemas/` and `editor_shared/vscode/schemas/` stay byte-identical).

```json
// $defs/RequirementDecl.properties: add
"blocks_promotion": { "type": "boolean", "description": "TVL 1.8 (RFC 0013): when false, promotion monitors of this requirement are reported and left out of the promotion join." }

// $defs/RuntimeAggregateDecl.properties.metric: extend
"examples": ["cost_usd", "latency_ms", "score"], "x-enum": ["cost_usd", "latency_ms", "score"]

// properties.evaluation_set.properties: add (holdout as in RFC 0008, plus examples and sealed)
"version":  { "type": "integer", "minimum": 0 },
"examples": { "type": "integer", "minimum": 0 },
"holdout": {
  "type": "object", "additionalProperties": false, "required": ["dataset"],
  "properties": {
    "dataset":  { "type": "string", "minLength": 1 },
    "seed":     { "type": "integer" },
    "digest":   { "type": "string", "pattern": "^sha256:[0-9a-f]{64}$" },
    "examples": { "type": "integer", "minimum": 0 },
    "sealed":   { "type": "boolean" }
  }
}

// properties (root): add
"realizations": {
  "type": "array",
  "description": "TVL 1.8 (RFC 0013): one Realization per requirement with a promotion monitor.",
  "items": { "$ref": "#/$defs/RealizationDecl" }
}

// $defs: add
"RealizationDecl": {
  "type": "object", "additionalProperties": false, "required": ["name", "requirement"],
  "properties": {
    "name":        { "$ref": "#/$defs/RuntimeIdent" },
    "requirement": { "$ref": "#/$defs/RuntimeIdent" },
    "status":      { "enum": ["confirmed", "stale"] },
    "implementation": { "type": "array", "items": { "$ref": "#/$defs/ImplementationRef" } },
    "checker":     { "type": "string" },
    "examples":    { "$ref": "#/$defs/RealizationExamples" }
  }
},
"ImplementationRef": {
  "type": "object", "additionalProperties": false,
  "description": "Exactly one of variable or code; checked by lints.",
  "properties": {
    "variable": { "type": "string", "pattern": "^[A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)*$" },
    "code":     { "type": "string" }
  }
},
"RealizationExamples": {
  "type": "object", "additionalProperties": false,
  "properties": {
    "tuning":  { "type": "integer", "minimum": 0 },
    "holdout": { "type": "integer", "minimum": 0 }
  }
}
```

`EvidenceDecl` (`J:1001`), `MonitorDecl` (`J:983`) and `DecisionDecl` (`J:1035`) are unchanged: `exact_aggregate_v1`,
`min_samples` and the source `evaluation_set` already exist. The `dataset` pattern of §2.3 and the `checker` id rule are lints, not schema rules. `code` is a plain string in the schema on purpose, so that a
wrong value reaches the lint and gets the dedicated code `realization_invalid_code_ident`. `tvl_version`'s description gains
"1.8 for requirements and Realizations". The EBNF `spec/grammar/tvl.ebnf` gains `realizations` in `module` (line 4), the four
`evaluation_set` keys (line 17) and `blocks_promotion` in `req_decl`. `tvl-lint` gains `--realizations`.

### 2.10 Worked example

A module with three requirements and three Realizations. Ids are neutral: `R1`, `R4`, `R6`, checkers `customer:M1`, `customer:M4`.
The module header follows `E14`. A checker registry (`tvl-checker-registry/1`) is a compile-time input, as for `E14`.

```yaml
tvl:
  module: examples.realizations.release_requirements
tvl_version: "1.8"
environment:
  snapshot_id: "2026-12-01T00:00:00Z"
evaluation_set:
  dataset: release_requirements_tuning
  version: 3
  examples: 50
  holdout:
    dataset: release_requirements_holdout
    digest: "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    examples: 26
    sealed: true
tvars:
  - name: prompt_variant
    type: enum[str]
    domain: [v1, v2, v3]
  - name: temperature
    type: enum[float]
    domain: [0.0, 0.3, 0.7]
  - name: max_output_tokens
    type: enum[int]
    domain: [256, 512, 1024]
objectives:
  - name: quality
    direction: maximize
promotion_policy:
  dominance: epsilon_pareto
  alpha: 0.05
  min_effect:
    quality: 0.02

requirements:
  - name: R1                       # accuracy: at most 10 % of examples fail checker M1
    kind: rate_bound
    unit: invocation
    violation: { checker: "customer:M1", label_in: [failed] }
    max_rate: 0.10
  - name: R4                       # safety: no example fails checker M4
    kind: zero_tolerance
    unit: invocation
    violation: { checker: "customer:M4", label_in: [failed] }
  - name: R6                       # cost: mean cost per invocation at most 0.05
    kind: aggregate_bound
    unit: invocation
    aggregate:
      op: mean
      metric: cost_usd
      source_digest: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    bound: { lte: 0.05 }

monitors:
  - name: R1_gate
    requirement: R1
    phase: promotion
    evidence: { source: evaluation_set }
    decision:
      method: clopper_pearson_rational_v2
      confidence: 0.95
      false_alarm_budget: 0.05
  - name: R4_gate
    requirement: R4
    phase: promotion
    evidence: { source: evaluation_set }
    decision: { method: exact_count_v1, min_samples: 12 }
  - name: R6_gate
    requirement: R6
    phase: promotion
    evidence: { source: evaluation_set }
    decision: { method: exact_aggregate_v1 }

realizations:
  - name: R1_realization
    requirement: R1
    status: confirmed
    implementation:
      - variable: prompt_variant
      - variable: temperature
    checker: "customer:M1"
    examples: { tuning: 40, holdout: 14 }
  - name: R4_realization
    requirement: R4
    status: confirmed
    implementation:
      - variable: prompt_variant
      - code: agent.redact_secrets
    checker: "customer:M4"
    examples: { tuning: 22, holdout: 12 }
  - name: R6_realization
    requirement: R6
    status: confirmed
    implementation:
      - variable: max_output_tokens
```

Reading it top to bottom. The Evaluation set has 50 tuning examples and a sealed Holdout of 26 at version 3. R1 is an
accuracy limit: at most 10 % may fail checker M1, judged at confidence 0.95. R4 is a safety limit: no example may fail
checker M4, and the monitor declares `min_samples: 12`. R6 is a cost limit judged at promotion on the Holdout. Each
Requirement has one Realization. R1 and R4 are tagged on the same Holdout examples where they overlap (14 + 12 is 26, and
40 + 22 is above 50), which §2.3 allows. R6 names no checker and no examples; the report shows its Metric `cost_usd` in the checker column.

`tvl-lint --realizations release_requirements.tvl.yml` prints:

```text
requirement  limit_form       blocks  realization     impl  checker      tuning  holdout  minimum  state             missing_part
R1           rate_bound       true    R1_realization  2     customer:M1  40      14       29       too_few_examples  examples
R4           zero_tolerance   true    R4_realization  2     customer:M4  22      12       12       realized          -
R6           aggregate_bound  true    R6_realization  1     cost_usd     -       -        -        realized          -

error  realization_too_few_examples  requirement=R1 partition=holdout have=14 minimum=29 missing_part=examples
note   R4: 12 clean holdout examples support a failure rate of at most 22 % at confidence 0.95
exit status: 1
```

R1 needs 29 Holdout examples at θ = 0.10 and c = 0.95 (the table of §2.6) and has 14, so it reports `too_few_examples`. Its
monitor could never answer MET, even with no failures. R4 meets its declared `min_samples` of 12. R6 needs only its
implementation component, and its Metric is stated by the requirement. The exit status is 1 because R1 blocks promotion and is not `realized`. Setting
`blocks_promotion: false` on R1 would turn the error into an `info` finding and leave R1 out of the join.

## 3. Compatibility

A conservative extension. A module that declares a version below 1.8 is unchanged in meaning, diagnostics and gate
decisions. Declaring `tvl_version: "1.8"` is the opt-in: from then on the realized rule of §2.5 applies, so a 1.8 module
with a promotion monitor and no Realization gets `requirement_not_realized`, even if it uses no other new construct. New constructs
need `tvl_version: "1.8"`; below it the existing code `declared_version_below_constructs` fires (`P:3737-3762`; the set of
accepted versions at `P:3745` is `1.3, 1.4, 1.5, 1.7`, and gains `1.8`). The realized rule of §2.5 applies only to modules
that declare 1.8. An older reader refuses the new root key and the new nested keys through the closed schemas
(`J:7`, `J:74`), instead of ignoring them. Repository examples that gate on the Evaluation set (`E14` and the book chapters
with promotion monitors) get a 1.8 twin, not an edit of the 1.3 file. For example, the twin of `E14` must declare
`decision.min_samples` on its `zero_tolerance` monitor.

## 4. Semantics and proofs

Add to the formal semantics (§2.9 and §12.7). Let M be a module with Requirements Q, Realizations Z, and monitors W.
Let `Promo(q)` hold iff q has a promotion-phase monitor, and `Blocks(q)` iff `blocks_promotion(q)` is true. For a promotion
monitor w of q let `min_k(q, w)` be `max(n*(θ, c), min_samples(w))` for `rate_bound`, `min_samples(w)` for `zero_tolerance`,
and 0 for `aggregate_bound`, and let `min_k(q)` be the maximum of `min_k(q, w)` over the promotion-phase monitors w of q.
Absent counts are read as 0.

**Definition (Realized).** For a 1.8 module,

    Realized(q) ⟺ ∃! z ∈ Z . z.requirement = q ∧ z.status = confirmed
                  ∧ evaluation_set.holdout is declared
                  ∧ at least one entry of z.implementation is a valid reference
                  ∧ (checker(q) defined ⟹ z.checker = checker(q))
                  ∧ (q is not aggregate_bound ⟹ z.examples.tuning ≥ 1 ∧ z.examples.holdout ≥ min_k(q)).

A valid reference is an entry with exactly one of `variable` resolving to a tvar or cvar, or `code` matching the identifier
pattern. The module is valid only if `Promo(q) ∧ Blocks(q) ⟹ Realized(q)` for every q, and the checker conjunct holds for
every q with `Promo(q)` whether or not `Blocks(q)`. The state of q is `too_few_examples` iff every conjunct holds except
`z.examples.holdout ≥ min_k(q)`.

**Lemma (minimum k).** For a `rate_bound` promotion monitor w, if n < `min_k(q, w)`, then gate row 7 of `R3:973` cannot fire
for any k. Proof. If n < `min_samples`, row 4 decides first. Otherwise n < n*, so (1 − θ)^n > 1 − c. P[Bin(n, θ) ≤ k] is a sum
of non-negative terms that grows with k, so for every k ≥ 0 it is at least P[Bin(n, θ) ≤ 0] = (1 − θ)^n > 1 − c. Row 7's
condition fails for every k. ∎ Hence the verdict is `BREACHED` (row 6) or `UNKNOWN(insufficient)` or
`UNKNOWN(inconclusive)`, and the gate is `Reject` or `NoDecision`, never `Promote`. The converse holds at k = 0, n ≥ `min_k(q, w)`.
The proof of the lemma is to be added to the companion and to the Lean development (`proofs/`) with the implementation; until
then this RFC states the gap rather than claiming a mechanized result.

The Realization lints are static facts about the module. They are not a theorem about the agent: §2.8 lists what stays
outside TVL.

## 5. Conformance

Case names (directories to follow the existing layout under `conformance/cases/`):

| Case | Input | Expected |
|---|---|---|
| `runtime/realizations/realized-all.yml` | the module of §2.10 with `holdout.examples: 40` and R1 holdout 29 (R4 stays 12) | no realization diagnostic; report all `realized` |
| `runtime/realizations/remove-implementation.yml` | R4 without `implementation` | `realization_missing_implementation`, R4, `missing_part=implementation` |
| `runtime/realizations/remove-checker.yml` | R4 without `checker` | `realization_missing_checker`, R4, `missing_part=checker` |
| `runtime/realizations/examples-below-minimum.yml` | the module of §2.10 | `realization_too_few_examples`, R1, 14 < 29 |
| `runtime/realizations/no-realization.yml` | R6 without a Realization | `requirement_not_realized`, R6 |
| `runtime/realizations/stale.yml` | R4 with `status: stale` | `requirement_not_realized`, R4 |
| `runtime/realizations/no-tuning-examples.yml` | tuning 0 | `realization_no_tuning_examples` |
| `runtime/realizations/checker-mismatch.yml` | `checker` differs from the predicate | `realization_checker_mismatch`; the same with `blocks_promotion: false` is still an error |
| `runtime/realizations/checker-not-realized.yml` | a checker in a `violation` predicate named by no Realization; a checker only in `among` | `checker_not_realized` for the first only |
| `runtime/realizations/holdout-not-declared.yml` | the module of §2.10 without `holdout` | `realization_holdout_not_declared`, `missing_part=examples` |
| `runtime/realizations/no-monitor-realization.yml` | Realization for a `recovery_time` requirement, no `examples` | reference checks only; report state `-` |
| `runtime/realizations/two-monitors-minimum.yml` | R1 with a second promotion monitor at c = 0.90 and a third at c = 0.95 | minimum is the larger; the message names its monitor |
| `runtime/realizations/min-samples-required.yml` | R4 monitor without `min_samples` | `realization_min_samples_required` |
| `runtime/realizations/unknown-requirement.yml`, `duplicate.yml`, `duplicate-name.yml`, `invalid-checker.yml` (`checker: "bad id"`), `dataset-not-identifier.yml` (`dataset: "my tuning set"`), `unknown-variable.yml`, `invalid-code-ident.yml`, `exceeds-partition.yml`, `unexpected-examples.yml` | one fault each | the matching error code |
| `runtime/realizations/checker-zero-tolerance-source.yml` | checker `zero_tolerance` with `backend_trace_metadata` | `runtime_zero_tolerance_checker_source` |
| `runtime/realizations/not-sealed.yml` | `sealed: false` | `holdout_not_sealed` (warning) |
| `runtime/realizations/version-below.yml` | `realizations` with `tvl_version: "1.7"` | `declared_version_below_constructs` |
| `runtime/realizations/non-blocking-warning.yml` | R1 with `blocks_promotion: false`, 14 examples | `info` (reported, not refused), not error |
| `runtime/promotion/realization-checker-zero-tolerance.yml` | counts k = 0 complete, n = 12; then k = 1 | `MET`; `BREACHED` |
| `runtime/promotion/realization-promotion-aggregate.yml` | `{n, sum, complete}`: complete mean within bound (checked as `sum` against `bound * n`); incomplete; n = 0; overlong `sum` | `MET`; `UNKNOWN(incomplete)`; `UNKNOWN(insufficient)`; `UNKNOWN(aggregate_precision_limit)` |
| `runtime/promotion/realization-non-blocking-excluded.yml` | non-blocking monitor `BREACHED`, others `MET` | `Promote`, breach reported |
| `runtime/promotion/realization-count-mismatch.yml` | bundle `n` differs from the Holdout count (no `among`) | readiness issue `realization_count_mismatch` |
| `runtime/promotion/realization-among-binding.yml` | `among` monitor: `n` below the count; `n` above it; `n` below `min_samples`; `n` between `min_samples` and n*, k = 0 | accepted; `realization_count_mismatch`; `UNKNOWN(insufficient)`; `UNKNOWN(inconclusive)` |
| `runtime/promotion/realization-minimum-unreachable.yml` | n = 28 at θ = 0.10, c = 0.95, k = 0 | never `MET` |

Also: schema sync (`tests/test_editor_schema_sync.py`), and `tvl-validate` accepts every existing 1.3 to 1.7 example unchanged.

## 6. Alternatives considered

1. **A named Wilson method.** Add a second decision method with an approximate range and use its smaller minimums.
   Rejected: it introduces two statistics for one monitor, it gives a weaker claim, and the gate would still answer
   `NoDecision` at the exact test's boundary. The one exact rule of §2.6 is the gate's own.
2. **Realization as fields of the requirement.** Rejected: the limit and what realizes it change independently, and one
   implementation component serves several Requirements.
3. **A `partitions` map instead of the `holdout` key of RFC 0008.** Rejected: two shapes for one idea.
4. **Example ids in the module.** Rejected: ids can be customer-chosen names. Counts plus a version are enough, and the
   tags live with the examples.
5. **A new requirement kind `check_bound`** instead of extending `zero_tolerance`. Rejected: the same gate rows already
   exist.
6. **Deriving the checker from the requirement** instead of restating it. Rejected: then "no checker" could not be reported
   as a missing part of a Realization. The mismatch lint keeps the two equal.
7. **Non-goals.** "Exactly x" for x below 1, and "at most x" on an accuracy check, are not statable and stay out by
   design: neither has a one-sided gate row.

## 7. Open questions

1. Accept the holdout shape of RFC 0008 inside this RFC, or wait for RFC 0008.
2. The language version number (1.8 is assumed).
3. `aggregate.source_digest` for Evaluation-set evidence: required as today, or optional when the gate set has a digest.
4. Whether a `status` beyond `confirmed` and `stale` is needed in the module (draft and retired are left to the authoring tool).
5. Whether tuning counts deserve a minimum.
6. Whether the checker-based `zero_tolerance` should also be allowed for runtime `customer_side` monitors now or later.
   This draft allows the evidence source in the lint, but defines meaning only at promotion.
7. Whether a metered Requirement (`aggregate_bound`) should carry example counts and a minimum. This draft says its
   testing component is empty by rule: every unit of the gate set is metered, and only completeness is checked. A reviewer
   objected that R6 in §2.10 is then `realized` with no stated count. The alternative is to record the partition totals
   and require `decision.min_samples`.
8. Whether the realized rule should also cover a checker-based requirement that has only runtime monitors. This draft
   requires a Realization only where a promotion monitor exists; a runtime-only requirement is listed with state `-`.

## 8. What an accepted change must ship

Per `formalization/README.md` (section "What an accepted spec change must include"):

- the schema change in `spec/grammar/tvl.schema.json`, with byte-identical copies in `vscode-tvl/schemas/` and
  `editor_shared/vscode/schemas/`, and the measurement-schema field for the aggregate outcome;
- `spec/grammar/tvl.ebnf` updates;
- the lints of §2.5 in `python/tvl/lints.py`, and `tvl-lint --realizations`;
- an entry for every new code in `docs/reference/error-codes.md`;
- the conformance cases of §5, registered in `conformance/expected/results.json`;
- the formal semantics update of §4 in `formalization/tvl-formal-semantics.md`, and the Lean proof of the lemma or a
  statement that it is not yet formalized;
- an entry in `CHANGELOG.md` under `[Unreleased]`;
- a language reference section "Requirements and Realizations" in `docs/reference/language.md`, with the worked example of
  §2.10 and the evidence rule of §2.6 in plain language;
- a 1.8 twin of `E14` and of the book chapters that gate on the Evaluation set (§3).
