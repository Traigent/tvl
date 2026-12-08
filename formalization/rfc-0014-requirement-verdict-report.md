# RFC 0014 — One verdict per Requirement: what was counted, the bound beside the limit, and the chance of passing

| | |
|---|---|
| **Status** | **Accepted** 2026-12-08 |
| **Language version** | none: **no TVL language change** (§5) |
| **Builds on** | RFC 0013 (Accepted 2026-12-07: Requirements, Realizations, §2.6 evidence rule, §4 minimum-k lemma) |

## 1. Summary

1. Every Requirement gets one verdict from a closed set of five values: `met`, `not_met`, `design_too_small`, `not_shown`, `NoDecision(<reason>)`.
2. `tvl-lint --realizations` and `tvl-ci-gate` print the counts, the exact bounds beside the limit, the minimum, and the chance of passing at two stated true rates, one row per promotion monitor.
3. A producer that shows its own verdict must compute it with this rule.
4. Tool output only. No TVL schema, field, enum or diagnostic code changes.

**What does not change.** The gate's answers and join; every limit, `confidence`, `false_alarm_budget`, `min_samples`; the minimum k of RFC 0013 §2.6; the states; diagnostic codes; the privacy rule (ids, counts, enums, code identifiers; no population id).

## 2. The fuller verdict

Notation: n examples (the Holdout count; at the gate, the monitor's reported `n`), k failures, limit θ (`max_rate`),
confidence c, false-alarm budget α, `min_samples` m (default 1).

**Exact bounds (same method as RFC 0013 §2.6, `clopper_pearson_rational_v2`).**
Upper bound U(n,k,c) is the p with P[Bin(n,p) ≤ k] = 1 − c (U = 1 if k = n). Lower bound L(n,k,1−α) is the p with
P[Bin(n,p) ≥ k] = α (L = 0 if k = 0). The monitor tests only when n ≥ m: then
BREACHED iff k ≥ 1 and P[Bin(n,θ) ≥ k] < α, checked first; **MET iff n ≥ m, the answer is not BREACHED, k < n, and P[Bin(n,θ) ≤ k] ≤ 1 − c.**
The cumulative probability falls as p rises, so **for n ≥ m only**: BREACHED ⇔ L > θ, and MET ⇔ U ≤ θ **and not BREACHED**
(the two regions can overlap: θ 0.2, c 0.02, α 0.5, n 2, k 1 satisfies the lower-tail test yet the monitor answers BREACHED). For n < m the answer is `UNKNOWN(insufficient)`
whatever the bounds say (θ 10 %, c 0.95, α 0.05, m 20, n 14, k 4: L = 10.4 % > θ, yet the answer is insufficient). Printed
bounds are rounded outward (U up, L down) to 0.1 pp, so a line can print `10.0%` beside a limit of `10.0%` and still be `met`
(θ 10 %, c 0.80, n 29, k 1). **The verdict is never derived from a bound**: it is a function of the monitor's answer
(below), so it cannot differ from the TVL test.

**Minimum and best bound.** min_k = max(n\*, m), n\* the smallest n with (1−θ)^n ≤ 1−c (RFC 0013 §2.6). The best case is
k = 0, with bound U(n,0,c) = 1 − (1−c)^(1/n); and n < n\* ⇔ U(n,0,c) > θ. So "design too small" reads as "even a perfect
score leaves the bound above the limit". For `zero_tolerance` min_k = m and the bound is the reporting convention at
c = 0.95; it decides nothing.

**Chance of passing.** pass(n,p) = P[the monitor answers MET | n, true failure rate p]. For `rate_bound`, MET holds exactly
for the set M(n) of k for which the monitor answers MET (the definition above, breach first; empty if n < m), so
pass(n,p) = Σ_{k ∈ M(n)} C(n,k)·p^k·(1−p)^(n−k). Summing over the lower-tail test alone would overstate it (same configuration at p = θ: 96 % by the lower-tail test, 64 % by the monitor).
For `zero_tolerance`, pass(n,p) = (1−p)^n when n ≥ m, else 0. The line states two true rates, fixed by the language of the
report, not chosen per module:

| Requirement | `pass_good` at | `pass_limit` at | Why |
|---|---|---|---|
| `rate_bound` | θ/2 | θ | θ/2 is an agent clearly inside the limit. At θ the chance can never exceed 1 − c, so the column shows the test is not fooled. |
| `zero_tolerance` | 1 % | 5 % | no limit rate exists; these show what a small count can and cannot separate. |
| `aggregate_bound` | - | - | metered, no sampling chance. |

Pass chance is not monotone in n, so a report that names the smallest n reaching 80 % promises nothing for larger n. Every bound and chance is printed for every count the schema accepts: the printed rounding is decided exactly (a guarded high-precision evaluation, repeated in exact arithmetic near a rounding boundary), and the limit and the stated true rates are printed as exact percentages. A note's search for a larger count stops at 700 and the note says so in words.

**The five values: a function of the monitor's answer.** Per promotion monitor, from what the gate's monitor code returns.
n and min_k enter only to split `UNKNOWN(inconclusive)`. Every answer has exactly one row:

| Monitor answer | Returned when | Gate outcome | Value |
|---|---|---|---|
| `MET` | rate_bound: n ≥ m, k < n, P[Bin(n,θ) ≤ k] ≤ 1−c; zero_tolerance: complete, k = 0, n ≥ m; aggregate holds | pass | `met` |
| `BREACHED` | rate_bound: n ≥ m, k ≥ 1, upper tail < α; zero_tolerance: complete, k ≥ 1, even if n < m; aggregate fails | Reject | `not_met` |
| `UNKNOWN(engine_required)` | unresolved or unplaceable units, checked first | NoDecision | `NoDecision(engine_required)` |
| `UNKNOWN(incomplete)` | zero_tolerance `complete` not true; aggregate `complete` false | NoDecision | `NoDecision(incomplete)` |
| `UNKNOWN(insufficient)` | rate_bound n < m; zero_tolerance k = 0, n < m; aggregate complete with n = 0; outcome missing or invalid | NoDecision | `design_too_small` |
| `UNKNOWN(inconclusive)` | rate_bound n ≥ m, neither MET nor BREACHED | NoDecision | `design_too_small` if n < min_k, else `not_shown` |
| `UNKNOWN(aggregate_precision_limit)` | aggregate sum or bound malformed or over length | NoDecision | `NoDecision(aggregate_precision_limit)` |

`design_too_small` for `insufficient` follows RFC 0013's own table of results. It also covers
`inconclusive` with n < min_k: no outcome of that size can be `met` (RFC 0013 §4 lemma). Malformed counts raise
`RuntimeClosedError` and refuse the run: an error, not a verdict. `tvl-lint`, with no observations, prints
`design_too_small` when n < min_k, else `not_shown`; `-` where no verdict applies (no promotion monitor, state `not_realized`).
The state column stays: state answers "is the module valid", the verdict answers "what can this evidence say".

**Several promotion monitors.** One Requirement may declare several. The gate joins monitor verdicts as
BREACHED > UNKNOWN > MET. The report prints one row per (Requirement, monitor) with that monitor's verdict and chance and,
when there are several, a row `*` for the Requirement: any `not_met` gives `not_met`; all `met` gives `met`; otherwise the
kind that a single monitor's own row order lists first (`NoDecision(reason)`, then `design_too_small`, then `not_shown`;
first declared monitor for several reasons). The gate does not rank UNKNOWN reasons, so that last step is report-only and
changes no gate outcome. Planning line `*`: when every monitor reads the same n (no `among`), the chance that all answer MET sums
over the intersection of the monitors' MET sets M(n). When monitors read different counts the `*` chances print `-`.

## 3. Report format

**`tvl-lint --realizations`** reads the file alone: no observations, so verdicts are `design_too_small`, `not_shown` or `-`.
One row per (Requirement, monitor). New columns `monitor` after `requirement`, `limit best_bound pass_good pass_limit`
after `minimum`, and `verdict` after `state`:

```text
requirement  monitor  limit_form      blocks  realization     impl  checker      tuning  holdout  minimum  limit  best_bound  pass_good  pass_limit  state             verdict           missing_part
R1           R1_gate  rate_bound      false   R1_realization  2     customer:M1  40      14       29       10.0%  19.3%       0.0%@5%    0.0%@10%    too_few_examples  design_too_small  examples
R4           R4_gate  zero_tolerance  true    R4_realization  2     customer:M4  22      12       12       0      22.1%       88.6%@1%   54.0%@5%    realized          not_shown         -

info  realization_too_few_examples  requirement=R1 partition=holdout have=14 minimum=29 missing_part=examples
note  R1: design too small to pass: 14 Holdout examples, best-case upper bound 19.3 % against limit 10 %; 29 is the least that can be met, and a true 5 % failure rate passes 22.6 % of the time at 29 and 81.3 % at 179
```

The RFC 0013 note "clean holdout examples support a failure rate" is removed: `best_bound` carries it. A Requirement whose
`pass_good` is below 80 % gets one note line like the one above. Two monitors on one Requirement (θ 10 %, n = 29; confidence 0.80 and 0.95):

```text
requirement  monitor  limit_form  holdout  minimum  limit  best_bound  pass_good  pass_limit  verdict
Q            gate_80  rate_bound  29       16       10.0%  5.4%        57.1%@5%   19.9%@10%   not_shown
Q            gate_95  rate_bound  29       29       10.0%  9.9%        22.6%@5%   4.7%@10%    not_shown
Q            *        rate_bound  29       29       10.0%  -           22.6%@5%   4.7%@10%    not_shown
```

**`tvl-ci-gate`** (bundle present). After `Reason:` it prints one table, replacing the line
`Non-blocking monitors not met`, which counted `UNKNOWN` as "not met":

```text
requirement  monitor  blocks  n   k  limit  upper_bound  lower_bound  minimum  pass_good  pass_limit  verdict
R1           R1_gate  false   14  4  10.0%  54.1%        10.4%        29       0.0%@5%    0.0%@10%    not_met
R3           R3_gate  false   10  1  10.0%  39.5%        0.5%         29       0.0%@5%    0.0%@10%    design_too_small
Q            gate_80  true    29  1  10.0%  10.0%        0.1%         16       57.1%@5%   19.9%@10%   met
Q            gate_95  true    29  1  10.0%  15.4%        0.1%         29       22.6%@5%   4.7%@10%    not_shown
Q            *        true    29  1  10.0%  -            -            29       22.6%@5%   4.7%@10%    not_shown
```

In JSON each `evidence.promotion_monitors.<name>` gains `requirement`, `limit`, `upper_bound`, `lower_bound`, `minimum`,
`pass_good`, `pass_limit`, `requirement_verdict` (string values); the monitor's own `verdict` and `reason` stay because the
join reads them. `summary.non_blocking_not_met` is deleted.

## 4. Conformance cases

Tool tests, not language-conformance cases (diagnostics are unchanged). Rate cases: θ 0.10, c 0.95, α 0.05, m 1.

| Input | Expected |
|---|---|
| n=29, k=0 | `met`, upper 9.9 % |
| n=29, k=1 | `not_shown`, upper 15.4 %, lower 0.1 % |
| n=14, k=0 | `design_too_small`, upper 19.3 % |
| n=14, k=4 | `not_met`, lower 10.4 % (breach outranks too small) |
| n=40, k=8 | `not_met`, upper 33.3 %, lower 10.3 % |
| n=10, k=1 | `design_too_small`, upper 39.5 % |
| θ 0.2, c 0.02, α 0.5, n=2, k=1 (breach is checked before MET) | monitor answers `BREACHED`, `not_met`; pass chance at true 20 % is `64.0%`, not 96.0% |
| m=20, n=14, k=4 (monitor answers `UNKNOWN(insufficient)`; L = 10.4 % is not used) | `design_too_small` |
| `aggregate_bound`, `complete: true`, n=0 | `design_too_small` (`UNKNOWN(insufficient)`) |
| `aggregate_bound`, malformed `sum` | `NoDecision(aggregate_precision_limit)` |
| two monitors, n=29, k=1, confidence 0.80 and 0.95 | rows `met`, `not_shown`; `*` row `not_shown`, chances `22.6%@5%`, `4.7%@10%` |
| two monitors, one answers BREACHED, one `UNKNOWN(incomplete)` | `*` row `not_met` |
| `zero_tolerance` m=12: n=12,k=0 / n=11,k=0 / n=12,k=1 | `met` / `design_too_small` / `not_met` |
| `zero_tolerance` n=12, `complete: false` | `NoDecision(incomplete)` |
| unresolved units `u` > 0, n=5 (below minimum) | `NoDecision(engine_required)` |
| lint, `aggregate_bound` | `verdict` `-`, columns `-` |
| pass chance, n=29 / n=179, θ=0.10 | `22.6%@5%`, `4.7%@10%` / `81.3%@5%`, `4.9%@10%` |
| gate JSON | `requirement_verdict` present; `summary.non_blocking_not_met` absent |

## 5. Language change or not

**No.** No TVL-file schema key, enum value or diagnostic code is added or renamed; what changes is tool output values and the
prose table of results in the language reference. Affected in this repository: `python/tvl/realizations.py` (columns,
`verdict`, bounds, pass chance), a shared pure module used by lint and gate, `python/tvl/promotion.py` (per-monitor fields;
`non_blocking_not_met` deleted), `tvl_tools/tvl_ci_gate/cli.py` (table), `docs/reference/language.md`,
`spec/promotion-gate-io.md`.

## 6. Decisions

1. **Name.** Prose and report say `design_too_small` for RFC 0013's `too few examples` result; the state `too_few_examples`
   and the code `realization_too_few_examples` keep their names.
2. **Stated true rates.** θ/2 and θ for rate limits, 1 % and 5 % for `zero_tolerance`: fixed, so reports compare.
3. **Delete `summary.non_blocking_not_met`** and its text line, with no alias.
4. **Checker accuracy counts** are not added to TVL: they would be self-asserted, no gate rule reads them, and a field would need a language change.
